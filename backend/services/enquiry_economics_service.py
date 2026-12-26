"""Sync enquiry_economics from quote rates, additional invoices, and SOB date."""
from __future__ import annotations

import datetime
from collections import defaultdict
from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session, joinedload

from backend.models.document import ShipmentDocument
from backend.models.enquiry_economics import EnquiryEconomics
from backend.models.final_quote import FinalQuote, FinalQuoteContainer
from backend.models.final_quote_overhead import FinalQuoteOverhead
from backend.models.finance import OverheadPayment
from backend.models.quote import Quote, QuoteContainer
from backend.models.shipment_status import ShipmentStatus
from backend.utils.logger import logger


@dataclass(frozen=True)
class AdditionalLineItem:
    """One additional-invoice document converted to INR for analytics."""

    doc_id: int
    enquiry_id: int
    description: str
    cost_inr: float
    revenue_inr: float
    created_at: Optional[datetime.datetime]

    @property
    def amount_inr(self) -> float:
        return self.cost_inr


def _charge_inr_amount(
    quantity: float,
    rate: float,
    currency: str,
    exchange_rate: float,
) -> float:
    if rate is None:
        return 0.0
    try:
        unit_rate = float(rate)
    except (TypeError, ValueError):
        return 0.0
    if unit_rate <= 0:
        return 0.0

    qty = float(quantity or 0)
    total = qty * unit_rate
    if (currency or "INR").upper() == "USD":
        return total * float(exchange_rate or 1.0)
    return total


def _client_exchange_rate(currency: str, exchange_rate: float, vendor_exchange_rate) -> float:
    """
    ROE for client (vendor) INR amount.
    Ignores placeholder vendor_exchange_rate=1.0 on non-INR lines when a real shipping-line ROE exists.
    """
    curr = (currency or "INR").upper()
    if curr == "INR":
        return 1.0

    line_ex = float(exchange_rate or 1.0)
    if vendor_exchange_rate is None:
        return line_ex
    try:
        vex = float(vendor_exchange_rate)
    except (TypeError, ValueError):
        return line_ex
    if vex <= 0:
        return line_ex
    # Common bad data: vendor_exchange_rate stored as 1.0 on USD lines
    if vex == 1.0 and line_ex != 1.0:
        return line_ex
    return vex


def _sum_container_charges_economics(containers) -> Tuple[float, float]:
    """Shipping-line rate -> cost; client (vendor) rate -> revenue."""
    cost = 0.0
    revenue = 0.0

    for container in containers or []:
        for charge in container.charges or []:
            if charge.account_type != "On Your Account":
                continue
            cost += _charge_inr_amount(
                charge.quantity,
                charge.rate,
                charge.currency,
                charge.exchange_rate,
            )
            revenue += _charge_inr_amount(
                charge.quantity,
                charge.vendor_rate,
                charge.currency,
                _client_exchange_rate(
                    charge.currency,
                    charge.exchange_rate,
                    getattr(charge, "vendor_exchange_rate", None),
                ),
            )

    return round(cost, 2), round(revenue, 2)


def _load_final_quote_for_enquiry(db: Session, enquiry_id: int) -> Optional[FinalQuote]:
    return (
        db.query(FinalQuote)
        .options(
            joinedload(FinalQuote.containers).joinedload(FinalQuoteContainer.charges)
        )
        .filter(FinalQuote.enquiry_id == enquiry_id)
        .first()
    )


def _load_accepted_quote_for_enquiry(db: Session, enquiry_id: int) -> Optional[Quote]:
    return (
        db.query(Quote)
        .options(joinedload(Quote.containers).joinedload(QuoteContainer.charges))
        .filter(Quote.enquiry_id == enquiry_id, Quote.status == "accepted")
        .order_by(Quote.updated_at.desc(), Quote.id.desc())
        .first()
    )


def _sum_quote_economics_for_enquiry(db: Session, enquiry_id: int) -> Tuple[float, float]:
    """
    Prefer post-SI final quote charges; fall back to accepted source quote.
    Many jobs never get a FinalQuote row, so telex-only sync was dropping main freight.
    """
    final_quote = _load_final_quote_for_enquiry(db, enquiry_id)
    if final_quote and (final_quote.containers or []):
        return _sum_container_charges_economics(final_quote.containers)

    accepted = _load_accepted_quote_for_enquiry(db, enquiry_id)
    if accepted:
        return _sum_container_charges_economics(accepted.containers)

    return 0.0, 0.0


def _sum_final_quote_economics(final_quote: FinalQuote) -> Tuple[float, float]:
    """Shipping-line rate -> cost; client (vendor) rate -> revenue."""
    return _sum_container_charges_economics(final_quote.containers)


def vendor_exchange_rate_from_quote_charges(containers, currency: str) -> Optional[float]:
    """
    Client/vendor ROE from final-quote (or accepted-quote) On-Your-Account lines.
    Prefers Ocean Freight in the same currency, then any matching currency line.
    """
    curr = (currency or "INR").upper()
    if curr == "INR":
        return 1.0

    ocean = None
    fallback = None
    for container in containers or []:
        for charge in container.charges or []:
            if getattr(charge, "account_type", None) != "On Your Account":
                continue
            if (getattr(charge, "currency", None) or "INR").upper() != curr:
                continue
            roe = _client_exchange_rate(
                charge.currency,
                getattr(charge, "exchange_rate", None),
                getattr(charge, "vendor_exchange_rate", None),
            )
            if not roe or roe <= 0:
                continue
            desc = (getattr(charge, "charge_description", None) or "").strip().lower()
            if desc == "ocean freight" and ocean is None:
                ocean = roe
            elif fallback is None:
                fallback = roe
    return ocean or fallback


def _positive_roe(raw, currency: Optional[str] = "INR") -> Optional[float]:
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return None
    if value <= 0:
        return None
    # Form default / placeholder — not a real USD/EUR/… rate.
    if (currency or "INR").upper() != "INR" and abs(value - 1.0) < 1e-9:
        return None
    return value


def iter_additional_invoice_charges(metadata: Optional[dict]) -> List[dict]:
    """
    Charge lines on one additional-invoice document.
    Prefers metadata['charges']; falls back to the legacy single-charge fields.
    """
    meta = metadata or {}
    raw_lines = meta.get("charges")
    lines: List[dict] = []
    if isinstance(raw_lines, list) and raw_lines:
        for row in raw_lines:
            if not isinstance(row, dict):
                continue
            lines.append(
                {
                    "charge_details": (row.get("charge_details") or meta.get("charge_details") or "").strip()
                    or "Additional Charge",
                    "hsn_sac": row.get("hsn_sac") or meta.get("hsn_sac"),
                    "amount": row.get("amount", meta.get("amount")),
                    "currency": (row.get("currency") or meta.get("currency") or "INR"),
                    "roe": row.get("roe", meta.get("roe", meta.get("exchange_rate"))),
                }
            )
    elif meta.get("amount") not in (None, "") or (meta.get("charge_details") or "").strip():
        lines.append(
            {
                "charge_details": (meta.get("charge_details") or "").strip() or "Additional Charge",
                "hsn_sac": meta.get("hsn_sac"),
                "amount": meta.get("amount"),
                "currency": meta.get("currency") or "INR",
                "roe": meta.get("roe", meta.get("exchange_rate")),
            }
        )
    return lines


def _additional_amount_to_inr(amount: float, currency: str, containers, exchange_rate) -> Optional[float]:
    from backend.services import invoice_quote_service

    curr = (currency or "INR").upper()
    try:
        _, _, taxable_inr = invoice_quote_service.taxable_inr_for_additional_amount(
            amount, curr, containers, exchange_rate=exchange_rate
        )
        return float(taxable_inr)
    except ValueError:
        if curr == "INR":
            return float(amount)
        return None


def _additional_line_from_charge(doc, charge: dict, containers) -> Optional[AdditionalLineItem]:
    try:
        amount = float(charge.get("amount", 0) or 0)
    except (TypeError, ValueError):
        return None
    if amount <= 0:
        return None

    curr = (charge.get("currency") or "INR").upper()
    quote_roe = vendor_exchange_rate_from_quote_charges(containers, curr)
    invoice_roe = _positive_roe(charge.get("roe"), curr)
    cost_roe = quote_roe if quote_roe is not None else invoice_roe
    revenue_roe = invoice_roe if invoice_roe is not None else quote_roe
    description = (charge.get("charge_details") or "").strip() or "Additional Charge"

    cost_inr = _additional_amount_to_inr(amount, curr, containers, cost_roe)
    revenue_inr = _additional_amount_to_inr(amount, curr, containers, revenue_roe)
    if cost_inr is None and revenue_inr is None:
        logger.warning(
            "Skipping additional invoice INR conversion enquiry_id=%s doc_id=%s "
            "currency=%s — missing ROE",
            getattr(doc, "enquiry_id", None),
            getattr(doc, "id", None),
            curr,
        )
        return None
    cost_inr = round(float(cost_inr or 0), 2)
    revenue_inr = round(float(revenue_inr or 0), 2)
    if cost_inr <= 0 and revenue_inr <= 0:
        return None
    return AdditionalLineItem(
        doc_id=int(getattr(doc, "id", 0) or 0),
        enquiry_id=int(getattr(doc, "enquiry_id", 0) or 0),
        description=description,
        cost_inr=cost_inr,
        revenue_inr=revenue_inr,
        created_at=getattr(doc, "created_at", None),
    )


def additional_line_items_from_doc(doc, containers) -> List[AdditionalLineItem]:
    """All charge lines on one additional-invoice document, converted to INR."""
    items: List[AdditionalLineItem] = []
    for charge in iter_additional_invoice_charges(getattr(doc, "metadata_info", None)):
        item = _additional_line_from_charge(doc, charge, containers)
        if item is not None:
            items.append(item)
    return items


def additional_line_item_from_doc(doc, containers) -> Optional[AdditionalLineItem]:
    """First charge on the document (legacy single-line callers)."""
    items = additional_line_items_from_doc(doc, containers)
    return items[0] if items else None


def list_additional_line_items(
    docs: Iterable,
    containers,
) -> List[AdditionalLineItem]:
    items: List[AdditionalLineItem] = []
    for doc in docs or []:
        items.extend(additional_line_items_from_doc(doc, containers))
    return items


def _containers_by_enquiry_ids(db: Session, enquiry_ids: Sequence[int]) -> Dict[int, list]:
    """Batch-load quote/final-quote containers used for additional-invoice ROE fallback."""
    ids = list({int(eid) for eid in enquiry_ids})
    result: Dict[int, list] = {eid: [] for eid in ids}
    if not ids:
        return result

    finals = (
        db.query(FinalQuote)
        .options(joinedload(FinalQuote.containers).joinedload(FinalQuoteContainer.charges))
        .filter(FinalQuote.enquiry_id.in_(ids))
        .all()
    )
    for final_quote in finals:
        if final_quote.containers:
            result[final_quote.enquiry_id] = list(final_quote.containers)

    remaining = [eid for eid in ids if not result[eid]]
    if remaining:
        accepted = (
            db.query(Quote)
            .options(joinedload(Quote.containers).joinedload(QuoteContainer.charges))
            .filter(Quote.enquiry_id.in_(remaining), Quote.status == "accepted")
            .order_by(Quote.updated_at.desc(), Quote.id.desc())
            .all()
        )
        for quote in accepted:
            if result[quote.enquiry_id]:
                continue
            if quote.containers:
                result[quote.enquiry_id] = list(quote.containers)

        remaining = [eid for eid in ids if not result[eid]]
    if remaining:
        latest = (
            db.query(Quote)
            .options(joinedload(Quote.containers).joinedload(QuoteContainer.charges))
            .filter(Quote.enquiry_id.in_(remaining))
            .order_by(Quote.created_at.desc())
            .all()
        )
        for quote in latest:
            if result[quote.enquiry_id]:
                continue
            if quote.containers:
                result[quote.enquiry_id] = list(quote.containers)

    return result


def list_additional_line_items_by_enquiry(
    db: Session,
    enquiry_ids: Sequence[int],
) -> Dict[int, List[AdditionalLineItem]]:
    """Load additional invoices for many enquiries (one document query, no N+1)."""
    ids = list({int(eid) for eid in enquiry_ids if eid is not None})
    grouped: Dict[int, List[AdditionalLineItem]] = {eid: [] for eid in ids}
    if not ids:
        return grouped

    docs = (
        db.query(ShipmentDocument)
        .filter(
            ShipmentDocument.enquiry_id.in_(ids),
            ShipmentDocument.document_type == "additionalInvoice",
        )
        .all()
    )
    if not docs:
        return grouped

    docs_by_enquiry: Dict[int, list] = defaultdict(list)
    for doc in docs:
        docs_by_enquiry[doc.enquiry_id].append(doc)

    containers_by_enquiry = _containers_by_enquiry_ids(db, list(docs_by_enquiry.keys()))
    for enquiry_id, enquiry_docs in docs_by_enquiry.items():
        grouped[enquiry_id] = list_additional_line_items(
            enquiry_docs,
            containers_by_enquiry.get(enquiry_id) or [],
        )
    return grouped


def list_additional_line_items_for_enquiry(
    db: Session,
    enquiry_id: int,
) -> List[AdditionalLineItem]:
    return list_additional_line_items_by_enquiry(db, [enquiry_id]).get(enquiry_id, [])


def _sum_additional_line_items_inr(db: Session, enquiry_id: int) -> Tuple[float, float]:
    """
    Additional invoices in INR:
      cost    = amount × final-quote vendor_exchange_rate
      revenue = amount × ROE saved on the additional invoice
    """
    items = list_additional_line_items_for_enquiry(db, enquiry_id)
    return (
        round(sum(item.cost_inr for item in items), 2),
        round(sum(item.revenue_inr for item in items), 2),
    )


def _get_ocean_freight_charge(db: Session, enquiry_id: int):
    """Ocean Freight charge row from this enquiry's final quote, if present."""
    final_quote = _load_final_quote_for_enquiry(db, enquiry_id)
    if not final_quote:
        return None
    for container in final_quote.containers or []:
        for charge in container.charges or []:
            desc = (charge.charge_description or "").strip().lower()
            if desc == "ocean freight":
                return charge
    return None


def get_ocean_freight_exchange_rate(db: Session, enquiry_id: int) -> Optional[float]:
    """Shipping-line Ex. Rate from Ocean Freight on the final quote."""
    charge = _get_ocean_freight_charge(db, enquiry_id)
    if not charge:
        return None
    try:
        ex = float(charge.exchange_rate or 0)
    except (TypeError, ValueError):
        return None
    return ex if ex > 0 else None


def get_ocean_freight_client_exchange_rate(db: Session, enquiry_id: int) -> Optional[float]:
    """Client (Cl. Ex.) rate from Ocean Freight on the final quote."""
    charge = _get_ocean_freight_charge(db, enquiry_id)
    if not charge:
        return None
    curr = (charge.currency or "INR").upper()
    if curr == "INR":
        return 1.0
    roe = _client_exchange_rate(
        charge.currency,
        charge.exchange_rate,
        getattr(charge, "vendor_exchange_rate", None),
    )
    return roe if roe and roe > 0 else None


def _overhead_conversion_rate(
    db: Session,
    enquiry_id: int,
    cost_impact: Optional[str],
) -> Optional[float]:
    """ROE for overhead conversion: shipping-line rate vs client rate by treatment."""
    if cost_impact == "deduct_from_client":
        return get_ocean_freight_client_exchange_rate(db, enquiry_id)
    return get_ocean_freight_exchange_rate(db, enquiry_id)


def overhead_amount_inr(
    db: Session,
    enquiry_id: int,
    amount,
    currency: Optional[str],
    cost_impact: Optional[str] = "add_to_shipping_line",
) -> float:
    """
    Convert an overhead line to INR.
    INR amounts pass through.
    Foreign currency uses Ocean Freight ROE from final quote:
      - add_to_shipping_line -> shipping-line Ex. Rate
      - deduct_from_client   -> client (Cl. Ex.) rate
    """
    try:
        amt = float(amount or 0)
    except (TypeError, ValueError):
        return 0.0
    if amt <= 0:
        return 0.0

    curr = (currency or "INR").upper()
    if curr == "INR":
        return round(amt, 2)

    roe = _overhead_conversion_rate(db, enquiry_id, cost_impact)
    if roe is None or roe <= 0:
        logger.warning(
            "Overhead INR conversion skipped enquiry_id=%s currency=%s impact=%s — "
            "Ocean Freight ROE missing on final quote",
            enquiry_id,
            curr,
            cost_impact,
        )
        return 0.0
    return round(amt * roe, 2)


def overhead_payment_from_final_quote(db: Session, payment_id: int) -> bool:
    if not payment_id:
        return False
    from backend.models.final_quote_overhead import FinalQuoteOverhead

    return (
        db.query(FinalQuoteOverhead.id)
        .filter(FinalQuoteOverhead.overhead_payment_id == payment_id)
        .first()
        is not None
    )


def serialize_overhead_payment(db: Session, row: OverheadPayment) -> dict:
    """API payload for an overhead payment including INR conversion."""
    line_roe = get_ocean_freight_exchange_rate(db, row.enquiry_id)
    client_roe = get_ocean_freight_client_exchange_rate(db, row.enquiry_id)
    applied_roe = _overhead_conversion_rate(db, row.enquiry_id, row.cost_impact)
    amount_inr = overhead_amount_inr(
        db, row.enquiry_id, row.amount, row.currency, row.cost_impact
    )
    payment_date = row.payment_date
    created_at = row.created_at
    modified_at = row.modified_at
    return {
        "id": row.id,
        "enquiry_id": row.enquiry_id,
        "overhead_id": row.overhead_id,
        "overhead_name": row.overhead_name,
        "payee_id": row.payee_id,
        "payee_name": row.payee_name,
        "pay_to_type": row.pay_to_type,
        "cost_impact": row.cost_impact,
        "description": row.description,
        "amount": row.amount,
        "currency": row.currency,
        "amount_inr": amount_inr,
        "ocean_freight_roe": line_roe,
        "ocean_freight_client_roe": client_roe,
        "applied_roe": applied_roe,
        "status": row.status,
        "utr_number": row.utr_number,
        "payment_date": payment_date.isoformat() if payment_date else None,
        "created_by": row.created_by,
        "from_final_quote": overhead_payment_from_final_quote(db, row.id),
        "zoho_bill_id": row.zoho_bill_id,
        "zoho_bill_number": row.zoho_bill_number,
        "zoho_sync_status": row.zoho_sync_status,
        "zoho_sync_error": row.zoho_sync_error,
        "zoho_synced_at": (
            row.zoho_synced_at.isoformat() if getattr(row, "zoho_synced_at", None) else None
        ),
        "zoho_utr_synced_at": (
            row.zoho_utr_synced_at.isoformat()
            if getattr(row, "zoho_utr_synced_at", None)
            else None
        ),
        "created_at": created_at.isoformat() if created_at else None,
        "modified_at": modified_at.isoformat() if modified_at else None,
    }


def _overhead_line_inr(
    db: Session,
    enquiry_id: int,
    *,
    amount,
    currency: Optional[str],
    cost_impact: Optional[str],
) -> float:
    return overhead_amount_inr(db, enquiry_id, amount, currency, cost_impact)


def _apply_overhead_line_to_totals(
    cost_add: float,
    revenue_deduct: float,
    *,
    inr_amount: float,
    cost_impact: Optional[str],
) -> Tuple[float, float]:
    if inr_amount <= 0:
        return cost_add, revenue_deduct
    if cost_impact == "deduct_from_client":
        revenue_deduct += inr_amount
    else:
        cost_add += inr_amount
    return cost_add, revenue_deduct


def _sum_overhead_economics(db: Session, enquiry_id: int) -> Tuple[float, float]:
    """
    Overheads for dashboard economics.
    Planned final-quote lines are authoritative until Finance books (paid/booked/UTR);
    then the payment row is used. Finance-only rows (no plan) always use the payment.
    """
    from backend.services.final_quote_overhead_service import overhead_payment_is_editable

    plans = (
        db.query(FinalQuoteOverhead)
        .filter(FinalQuoteOverhead.enquiry_id == enquiry_id)
        .all()
    )
    payments = (
        db.query(OverheadPayment)
        .filter(OverheadPayment.enquiry_id == enquiry_id)
        .all()
    )
    payment_by_id = {p.id: p for p in payments}
    covered_payment_ids: set[int] = set()

    cost_add = 0.0
    revenue_deduct = 0.0

    for plan in plans:
        payment = (
            payment_by_id.get(plan.overhead_payment_id)
            if plan.overhead_payment_id
            else None
        )
        if payment:
            covered_payment_ids.add(payment.id)

        if payment and not overhead_payment_is_editable(payment):
            amount, currency, impact = (
                payment.amount,
                payment.currency,
                payment.cost_impact,
            )
        else:
            amount, currency, impact = (
                plan.amount,
                plan.currency,
                plan.cost_impact,
            )

        inr = _overhead_line_inr(
            db, enquiry_id, amount=amount, currency=currency, cost_impact=impact
        )
        cost_add, revenue_deduct = _apply_overhead_line_to_totals(
            cost_add, revenue_deduct, inr_amount=inr, cost_impact=impact
        )

    for payment in payments:
        if payment.id in covered_payment_ids:
            continue
        inr = _overhead_line_inr(
            db,
            enquiry_id,
            amount=payment.amount,
            currency=payment.currency,
            cost_impact=payment.cost_impact,
        )
        cost_add, revenue_deduct = _apply_overhead_line_to_totals(
            cost_add,
            revenue_deduct,
            inr_amount=inr,
            cost_impact=payment.cost_impact,
        )

    return round(cost_add, 2), round(revenue_deduct, 2)


def _status_date(value) -> Optional[datetime.date]:
    if not value:
        return None
    return value.date() if isinstance(value, datetime.datetime) else value


def get_sob_date_for_enquiry(db: Session, enquiry_id: int) -> Optional[datetime.date]:
    """Return the SOB date from shipment_statuses, if set."""
    status = (
        db.query(ShipmentStatus)
        .filter(ShipmentStatus.enquiry_id == enquiry_id)
        .first()
    )
    if not status:
        return None
    return _status_date(status.sob)


def is_booking_cancelled_for_enquiry(db: Session, enquiry_id: int) -> bool:
    """True when the trip booking was marked cancelled (overheads may still apply)."""
    status = (
        db.query(ShipmentStatus.booking_cancelled_at)
        .filter(ShipmentStatus.enquiry_id == enquiry_id)
        .first()
    )
    if not status:
        return False
    return status[0] is not None


def merge_enquiry_economics_components(
    *,
    booking_cancelled: bool,
    quote_cost: float,
    quote_revenue: float,
    additional_cost: float,
    additional_revenue: float,
    overhead_cost: float,
    overhead_deduct: float,
) -> Tuple[float, float]:
    """
    Combine quote, additional-invoice, and overhead slices into stored economics.
    Cancelled bookings exclude freight quote cost/revenue; additional invoices and overheads remain.
    """
    if booking_cancelled:
        cost = additional_cost + overhead_cost
        revenue = additional_revenue - overhead_deduct
    else:
        cost = quote_cost + additional_cost + overhead_cost
        revenue = quote_revenue + additional_revenue - overhead_deduct
    return round(cost, 2), round(revenue, 2)


def get_si_date_for_enquiry(db: Session, enquiry_id: int) -> Optional[datetime.date]:
    """Return the SI submitted date from shipment_statuses, if set."""
    status = (
        db.query(ShipmentStatus)
        .filter(ShipmentStatus.enquiry_id == enquiry_id)
        .first()
    )
    if not status:
        return None
    return _status_date(status.si_submitted)


def has_quote_economics_source(db: Session, enquiry_id: int) -> bool:
    """True when a final quote or accepted source quote exists for the enquiry."""
    if (
        db.query(FinalQuote.id)
        .filter(FinalQuote.enquiry_id == enquiry_id)
        .first()
    ):
        return True
    return (
        db.query(Quote.id)
        .filter(Quote.enquiry_id == enquiry_id, Quote.status == "accepted")
        .first()
        is not None
    )


def quote_economics_source_label(db: Session, enquiry_id: int) -> Optional[str]:
    """Return 'final' | 'initial' | None for which charge book drives economics."""
    final_quote = _load_final_quote_for_enquiry(db, enquiry_id)
    if final_quote and (final_quote.containers or []):
        return "final"
    if _load_accepted_quote_for_enquiry(db, enquiry_id):
        return "initial"
    return None


def eligible_enquiry_ids_for_economics(db: Session) -> list[int]:
    """
    Enquiries that should carry cost / revenue / gross margin:
      - non-void, stage >= 3 (moved to tracking), and
      - final quote exists, or accepted initial quote, or additional invoice.
    """
    from backend.models.enquiry import Enquiry

    tracking_ids = {
        row[0]
        for row in db.query(Enquiry.id)
        .filter(Enquiry.is_void == False, Enquiry.stage >= 3)
        .all()
    }
    if not tracking_ids:
        return []

    quote_ids = {
        row[0]
        for row in db.query(FinalQuote.enquiry_id)
        .filter(FinalQuote.enquiry_id.in_(tracking_ids))
        .distinct()
        .all()
    } | {
        row[0]
        for row in db.query(Quote.enquiry_id)
        .filter(Quote.enquiry_id.in_(tracking_ids), Quote.status == "accepted")
        .distinct()
        .all()
    } | {
        row[0]
        for row in db.query(ShipmentDocument.enquiry_id)
        .filter(
            ShipmentDocument.enquiry_id.in_(tracking_ids),
            ShipmentDocument.document_type == "additionalInvoice",
        )
        .distinct()
        .all()
    }
    return sorted(quote_ids)


def compute_enquiry_economics(db: Session, enquiry_id: int) -> Tuple[float, float]:
    quote_cost, quote_revenue = _sum_quote_economics_for_enquiry(db, enquiry_id)
    additional_cost, additional_revenue = _sum_additional_line_items_inr(db, enquiry_id)
    overhead_cost, overhead_deduct = _sum_overhead_economics(db, enquiry_id)
    booking_cancelled = is_booking_cancelled_for_enquiry(db, enquiry_id)
    return merge_enquiry_economics_components(
        booking_cancelled=booking_cancelled,
        quote_cost=quote_cost,
        quote_revenue=quote_revenue,
        additional_cost=additional_cost,
        additional_revenue=additional_revenue,
        overhead_cost=overhead_cost,
        overhead_deduct=overhead_deduct,
    )


def sync_enquiry_economics(
    db: Session,
    enquiry_id: int,
    *,
    commit: bool = False,
) -> Optional[EnquiryEconomics]:
    """
    Upsert enquiry_economics for an enquiry from final/accepted quote + additional line items.
    Also syncs sob_date from shipment_statuses.
    Skips when there is no quote source and no additional invoices.
    """
    from backend.services.final_quote_overhead_service import (
        reconcile_planned_overheads_to_payments,
    )

    reconcile_planned_overheads_to_payments(db, enquiry_id)

    additional_cost, additional_revenue = _sum_additional_line_items_inr(db, enquiry_id)
    overhead_cost, overhead_deduct = _sum_overhead_economics(db, enquiry_id)
    booking_cancelled = is_booking_cancelled_for_enquiry(db, enquiry_id)
    has_overhead_economics = overhead_cost > 0 or overhead_deduct > 0
    has_additional_economics = additional_cost > 0 or additional_revenue > 0
    if (
        not has_quote_economics_source(db, enquiry_id)
        and not has_additional_economics
        and not has_overhead_economics
    ):
        return None

    cost_inr, revenue_inr = compute_enquiry_economics(db, enquiry_id)
    sob_date = get_sob_date_for_enquiry(db, enquiry_id)
    si_date = get_si_date_for_enquiry(db, enquiry_id)
    now = datetime.datetime.utcnow()

    record = (
        db.query(EnquiryEconomics)
        .filter(EnquiryEconomics.enquiry_id == enquiry_id)
        .first()
    )
    if record is None:
        record = EnquiryEconomics(
            enquiry_id=enquiry_id,
            cost_inr=cost_inr,
            revenue_inr=revenue_inr,
            sob_date=sob_date,
            si_date=si_date,
            created_at=now,
            updated_at=now,
        )
        db.add(record)
    else:
        record.cost_inr = cost_inr
        record.revenue_inr = revenue_inr
        record.sob_date = sob_date
        record.si_date = si_date
        record.updated_at = now

    if commit:
        db.commit()
        db.refresh(record)

    logger.info(
        "Synced enquiry economics enquiry_id=%s cost_inr=%s revenue_inr=%s "
        "sob_date=%s si_date=%s",
        enquiry_id,
        cost_inr,
        revenue_inr,
        sob_date,
        si_date,
    )
    return record


def sync_enquiry_economics_sob_date(
    db: Session,
    enquiry_id: int,
    *,
    commit: bool = False,
) -> Optional[EnquiryEconomics]:
    """Update only sob_date on an existing economics row (or no-op if none)."""
    return sync_enquiry_economics_milestone_dates(db, enquiry_id, commit=commit)


def sync_enquiry_economics_milestone_dates(
    db: Session,
    enquiry_id: int,
    *,
    commit: bool = False,
) -> Optional[EnquiryEconomics]:
    """Update sob_date and si_date on an existing economics row (or no-op if none)."""
    record = (
        db.query(EnquiryEconomics)
        .filter(EnquiryEconomics.enquiry_id == enquiry_id)
        .first()
    )
    if record is None:
        return None

    record.sob_date = get_sob_date_for_enquiry(db, enquiry_id)
    record.si_date = get_si_date_for_enquiry(db, enquiry_id)
    record.updated_at = datetime.datetime.utcnow()

    if commit:
        db.commit()
        db.refresh(record)

    return record
