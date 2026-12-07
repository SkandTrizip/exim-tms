"""Push TMS payables (shipping / overhead) to Zoho Books as Bills."""

from __future__ import annotations

import datetime
from typing import Literal, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models.enquiry import Enquiry
from backend.models.finance import OverheadPayment, ShippingPayment
from backend.models.payee import Payee
from backend.models.quote import Quote
from backend.models.shipment_status import ShipmentStatus
from backend.services import zoho_books_client
from backend.services.enquiry_economics_service import overhead_amount_inr
from backend.services.zoho_token_service import zoho_is_configured, zoho_payables_enabled
from backend.utils.logger import logger

PayableKind = Literal["shipping_payment", "overhead_payment"]


def _today_iso() -> str:
    return datetime.date.today().isoformat()


def _mark_sync(
    record,
    *,
    status: str,
    bill_id: Optional[str] = None,
    bill_number: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    record.zoho_sync_status = status
    if bill_id is not None:
        record.zoho_bill_id = bill_id
    if bill_number is not None:
        record.zoho_bill_number = bill_number
    record.zoho_sync_error = (error or "")[:2000] if error else None
    record.zoho_synced_at = datetime.datetime.utcnow() if status == "synced" else record.zoho_synced_at


def _resolve_vendor_id_for_overhead(db: Session, row: OverheadPayment) -> Tuple[str, str]:
    vendor_name = (row.payee_name or "").strip()
    if row.payee_id:
        payee = db.query(Payee).filter(Payee.id == row.payee_id).first()
        if payee:
            zoho_id = getattr(payee, "zoho_vendor_id", None)
            if zoho_id:
                return str(zoho_id), payee.payee_name or vendor_name
            vendor_name = payee.payee_name or vendor_name
    if not vendor_name:
        raise ValueError("Payee / vendor name is required to book a bill in Zoho.")
    contact_id = zoho_books_client.search_vendor_contact_id(vendor_name)
    if not contact_id:
        raise ValueError(
            f"No Zoho vendor contact found for '{vendor_name}'. "
            "Create the vendor in Zoho Books or set zoho_vendor_id on the payee master."
        )
    return contact_id, vendor_name


def _resolve_vendor_id_for_shipping(db: Session, enquiry_id: int) -> Tuple[str, str]:
    quote = _accepted_quote(db, enquiry_id)
    line_name = (quote.shipping_line if quote else None) or "Shipping Line"
    contact_id = zoho_books_client.search_vendor_contact_id(line_name)
    if not contact_id:
        raise ValueError(
            f"No Zoho vendor contact found for shipping line '{line_name}'. "
            "Add the vendor in Zoho Books with the same name."
        )
    return contact_id, line_name


def _enquiry_ref(db: Session, enquiry_id: int) -> str:
    enq = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    return (enq.enquiry_number if enq else None) or f"Job-{enquiry_id}"


def _accepted_quote(db: Session, enquiry_id: int) -> Optional[Quote]:
    return (
        db.query(Quote)
        .filter(Quote.enquiry_id == enquiry_id, Quote.status == "accepted")
        .order_by(Quote.id.desc())
        .first()
    )


def format_shipping_line_zoho_bill_notes(
    *,
    bl_number: Optional[str] = None,
    vessel: Optional[str] = None,
    voyage: Optional[str] = None,
    pol: Optional[str] = None,
    pod: Optional[str] = None,
) -> str:
    """Notes format for Zoho shipping-line bills (finance / accounts)."""
    segments: list[str] = []
    bl = (bl_number or "").strip()
    if bl:
        segments.append(f"B/L No:-{bl}")

    vessel_s = (vessel or "").strip()
    voyage_s = (voyage or "").strip()
    if vessel_s or voyage_s:
        if vessel_s and voyage_s:
            vv = f"{vessel_s} Voy- {voyage_s}"
        else:
            vv = vessel_s or voyage_s
        segments.append(f"Vessel/Voyage-{vv}")

    pol_s = (pol or "").strip()
    if pol_s:
        segments.append(f"POL-{pol_s}")

    pod_s = (pod or "").strip()
    if not segments and not pod_s:
        return ""
    text = ", ".join(segments)
    if pod_s:
        text = f"{text},  POD-{pod_s}" if text else f"POD-{pod_s}"
    return text[:1000]


def _shipping_line_bill_notes(db: Session, enquiry_id: int, *, fallback_job_no: str, vendor_name: str) -> str:
    enq = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    status = (
        db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()
    )
    quote = _accepted_quote(db, enquiry_id)

    bl_number = (status.master_number if status else None) or None
    vessel = (
        (status.vessel if status else None)
        or (enq.vessel if enq else None)
        or None
    )
    voyage = (
        (status.voyage if status else None)
        or (enq.voyage_no if enq else None)
        or None
    )
    pol = (
        (status.port_of_origin if status else None)
        or (quote.port_of_loading if quote else None)
        or (enq.preferred_origin_port if enq else None)
        or (enq.origin if enq else None)
    )
    pod = (
        (status.final_destination if status else None)
        or (quote.port_of_discharge if quote else None)
        or (enq.preferred_destination_port if enq else None)
        or (enq.destination if enq else None)
    )

    formatted = format_shipping_line_zoho_bill_notes(
        bl_number=bl_number,
        vessel=vessel,
        voyage=voyage,
        pol=pol,
        pod=pod,
    )
    if formatted:
        return formatted
    return f"Atlas TMS · {fallback_job_no} · Vendor: {vendor_name}"[:1000]


def sync_shipping_payment_bill(db: Session, payment_id: int, *, force: bool = False) -> ShippingPayment:
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")

    row = db.query(ShippingPayment).filter(ShippingPayment.id == payment_id).first()
    if not row:
        raise ValueError("Shipping payment not found")
    if row.zoho_bill_id and row.zoho_sync_status == "synced" and not force:
        return row

    vendor_id, vendor_name = _resolve_vendor_id_for_shipping(db, row.enquiry_id)
    job_no = _enquiry_ref(db, row.enquiry_id)
    ref = (row.vendor_bill_number or "").strip() or f"TMS-SP-{row.id}"
    desc = row.description or row.payment_type or "Shipping line payment"
    amount = float(row.amount or 0)
    if amount <= 0:
        raise ValueError("Payment amount must be greater than zero to create a Zoho bill.")

    line_items = [
        {
            "name": desc[:200],
            "description": f"{job_no} · {desc}"[:500],
            "rate": round(amount, 2),
            "quantity": 1,
        }
    ]
    notes = _shipping_line_bill_notes(
        db, row.enquiry_id, fallback_job_no=job_no, vendor_name=vendor_name
    )

    try:
        resp = zoho_books_client.create_bill(
            vendor_id=vendor_id,
            bill_date=_today_iso(),
            reference_number=ref,
            line_items=line_items,
            notes=notes,
        )
        bill = resp.get("bill") or {}
        bill_id = str(bill.get("bill_id") or "")
        bill_number = str(bill.get("bill_number") or bill.get("bill_id") or "")
        if not bill_id:
            raise ValueError(f"Unexpected Zoho response: {resp}")
        _mark_sync(row, status="synced", bill_id=bill_id, bill_number=bill_number, error=None)
        db.commit()
        db.refresh(row)
        logger.info("Zoho bill created for shipping_payment id=%s bill_id=%s", row.id, bill_id)
        return row
    except Exception as exc:
        _mark_sync(row, status="failed", error=str(exc))
        db.commit()
        db.refresh(row)
        raise


def sync_overhead_payment_bill(db: Session, overhead_payment_id: int, *, force: bool = False) -> OverheadPayment:
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")
    if not zoho_payables_enabled():
        raise ValueError("Zoho payables integration is disabled.")

    row = db.query(OverheadPayment).filter(OverheadPayment.id == overhead_payment_id).first()
    if not row:
        raise ValueError("Overhead payment not found")
    if row.zoho_bill_id and row.zoho_sync_status == "synced" and not force:
        return row

    vendor_id, vendor_name = _resolve_vendor_id_for_overhead(db, row)
    job_no = _enquiry_ref(db, row.enquiry_id)
    ref = f"TMS-OV-{row.id}"
    inr_amount = overhead_amount_inr(
        db, row.enquiry_id, row.amount, row.currency, row.cost_impact
    )
    amount = inr_amount if inr_amount > 0 else float(row.amount or 0)
    if amount <= 0:
        raise ValueError("Overhead amount must be greater than zero to create a Zoho bill.")

    overhead_label = row.overhead_name or "Overhead"
    line_items = [
        {
            "name": overhead_label[:200],
            "description": (row.description or f"{job_no} · {overhead_label}")[:500],
            "rate": round(amount, 2),
            "quantity": 1,
        }
    ]
    notes = (
        f"Atlas TMS overhead payment id={row.id} · {job_no} · "
        f"Impact: {row.cost_impact} · Payee: {vendor_name}"
    )

    try:
        resp = zoho_books_client.create_bill(
            vendor_id=vendor_id,
            bill_date=_today_iso(),
            reference_number=ref,
            line_items=line_items,
            notes=notes,
        )
        bill = resp.get("bill") or {}
        bill_id = str(bill.get("bill_id") or "")
        bill_number = str(bill.get("bill_number") or bill.get("bill_id") or "")
        if not bill_id:
            raise ValueError(f"Unexpected Zoho response: {resp}")
        _mark_sync(row, status="synced", bill_id=bill_id, bill_number=bill_number, error=None)
        db.commit()
        db.refresh(row)
        logger.info("Zoho bill created for overhead_payment id=%s bill_id=%s", row.id, bill_id)
        return row
    except Exception as exc:
        _mark_sync(row, status="failed", error=str(exc))
        db.commit()
        db.refresh(row)
        raise