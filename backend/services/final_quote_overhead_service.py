"""Sync optional planned overheads from final quote save → Finance overhead_payments."""

from __future__ import annotations

from typing import List, Optional, Set

from fastapi import HTTPException
from sqlalchemy.orm import Session

from backend.models.final_quote import FinalQuote
from backend.models.final_quote_overhead import FinalQuoteOverhead
from backend.models.finance import OverheadPayment
from backend.models.overhead import Overhead
from backend.schemas.final_quote import FinalQuoteOverheadPlan
from backend.services.enquiry_economics_service import (
    _overhead_conversion_rate,
    sync_enquiry_economics,
)
from backend.services.payee_service import resolve_payee_for_booking
from backend.utils.logger import logger


def _validate_plan_line(
    db: Session,
    enquiry_id: int,
    line: FinalQuoteOverheadPlan,
    overhead_name: str,
) -> None:
    if line.amount <= 0:
        raise HTTPException(
            status_code=400,
            detail=f"Overhead '{overhead_name}' amount must be greater than zero.",
        )
    currency = (line.currency or "INR").upper()
    if currency != "INR":
        roe = _overhead_conversion_rate(db, enquiry_id, line.cost_impact)
        if roe is None or roe <= 0:
            rate_label = (
                "client (Cl. Ex.) rate"
                if line.cost_impact == "deduct_from_client"
                else "shipping-line exchange rate"
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot plan {currency} overhead '{overhead_name}' — Ocean Freight {rate_label} "
                    "not set on this final quote."
                ),
            )


def _payment_is_editable(payment: OverheadPayment) -> bool:
    status = (payment.status or "to_be_booked").lower()
    if status in ("paid", "booked"):
        return False
    if payment.utr_number:
        return False
    return True


def overhead_payment_is_editable(payment: OverheadPayment) -> bool:
    """Public alias for Finance PATCH and planned-overhead sync."""
    return _payment_is_editable(payment)


def propagate_overhead_master_to_bookings(
    db: Session,
    overhead_id: int,
    *,
    overhead_name: Optional[str] = None,
    amount: Optional[float] = None,
    currency: Optional[str] = None,
    description: Optional[str] = None,
) -> List[int]:
    """
    Push catalogue edits onto editable Finance bookings (and linked final-quote
    plan rows). Booked/paid rows are left unchanged. Returns enquiry ids to resync.
    """
    if amount is None and currency is None and overhead_name is None and description is None:
        return []

    payments = (
        db.query(OverheadPayment)
        .filter(OverheadPayment.overhead_id == overhead_id)
        .all()
    )
    enquiry_ids: List[int] = []
    seen: Set[int] = set()

    for payment in payments:
        if not _payment_is_editable(payment):
            logger.info(
                "Skipped propagating overhead master id=%s to payment id=%s (already booked/paid)",
                overhead_id,
                payment.id,
            )
            continue

        dirty = False
        if overhead_name is not None and payment.overhead_name != overhead_name:
            payment.overhead_name = overhead_name
            dirty = True
        if amount is not None and payment.amount != amount:
            payment.amount = amount
            dirty = True
        if currency is not None:
            curr = (currency or "INR").upper()
            if (payment.currency or "INR").upper() != curr:
                payment.currency = curr
                dirty = True
        if description is not None and payment.description != description:
            payment.description = description
            dirty = True

        if not dirty:
            continue

        plan = (
            db.query(FinalQuoteOverhead)
            .filter(FinalQuoteOverhead.overhead_payment_id == payment.id)
            .first()
        )
        if plan:
            if overhead_name is not None:
                plan.overhead_name = payment.overhead_name
            if amount is not None:
                plan.amount = payment.amount
            if currency is not None:
                plan.currency = payment.currency
            if description is not None:
                plan.description = payment.description

        if payment.enquiry_id not in seen:
            seen.add(payment.enquiry_id)
            enquiry_ids.append(payment.enquiry_id)

        logger.info(
            "Propagated overhead master id=%s to payment id=%s enquiry=%s amount=%s",
            overhead_id,
            payment.id,
            payment.enquiry_id,
            payment.amount,
        )

    return enquiry_ids


def reconcile_planned_overheads_to_payments(db: Session, enquiry_id: int) -> int:
    """Align editable Finance overhead rows with saved final-quote plan amounts."""
    plans = (
        db.query(FinalQuoteOverhead)
        .filter(FinalQuoteOverhead.enquiry_id == enquiry_id)
        .all()
    )
    updated = 0
    for plan in plans:
        if not plan.overhead_payment_id:
            continue
        payment = (
            db.query(OverheadPayment)
            .filter(OverheadPayment.id == plan.overhead_payment_id)
            .first()
        )
        if not payment or not _payment_is_editable(payment):
            continue
        dirty = False
        if payment.amount != plan.amount:
            payment.amount = plan.amount
            dirty = True
        plan_currency = (plan.currency or "INR").upper()
        if (payment.currency or "INR").upper() != plan_currency:
            payment.currency = plan_currency
            dirty = True
        if (payment.cost_impact or "add_to_shipping_line") != (
            plan.cost_impact or "add_to_shipping_line"
        ):
            payment.cost_impact = plan.cost_impact
            dirty = True
        if dirty:
            updated += 1
            logger.info(
                "Reconciled overhead payment id=%s from final quote plan id=%s enquiry=%s amount=%s",
                payment.id,
                plan.id,
                enquiry_id,
                plan.amount,
            )
    return updated


def _linked_overhead_payment_ids(db: Session, enquiry_id: int) -> Set[int]:
    rows = (
        db.query(FinalQuoteOverhead.overhead_payment_id)
        .filter(FinalQuoteOverhead.enquiry_id == enquiry_id)
        .all()
    )
    return {row[0] for row in rows if row[0] is not None}


def _find_unlinked_editable_payment(
    db: Session,
    enquiry_id: int,
    *,
    overhead_id: Optional[int],
    overhead_name: str,
    cost_impact: str,
) -> Optional[OverheadPayment]:
    """Reuse a Finance-booked overhead row instead of creating a duplicate."""
    linked = _linked_overhead_payment_ids(db, enquiry_id)
    candidates = (
        db.query(OverheadPayment)
        .filter(OverheadPayment.enquiry_id == enquiry_id)
        .order_by(OverheadPayment.id.asc())
        .all()
    )
    name_key = (overhead_name or "").strip().lower()
    impact = (cost_impact or "add_to_shipping_line").strip()
    for row in candidates:
        if row.id in linked or not _payment_is_editable(row):
            continue
        if overhead_id and row.overhead_id == overhead_id:
            return row
        if (row.overhead_name or "").strip().lower() == name_key and (row.cost_impact or "") == impact:
            return row
    return None


def _resolve_overhead_name(db: Session, line: FinalQuoteOverheadPlan) -> str:
    if line.overhead_name:
        return line.overhead_name.strip()
    if line.overhead_id:
        ov = db.query(Overhead).filter(Overhead.id == line.overhead_id).first()
        if ov and ov.overhead_name:
            return ov.overhead_name
    raise HTTPException(status_code=400, detail="Overhead type is required for each planned overhead.")


def _resolve_pay_recipient(
    db: Session,
    line: FinalQuoteOverheadPlan,
    final: FinalQuote,
) -> tuple[str, Optional[int], Optional[str]]:
    pay_to_type = (line.pay_to_type or "payee").strip().lower()
    if pay_to_type not in ("payee", "shipping_line"):
        raise HTTPException(status_code=400, detail="Invalid pay to type for planned overhead.")

    if pay_to_type == "shipping_line":
        name = (line.pay_to_name or final.shipping_line or "").strip()
        if not name:
            raise HTTPException(
                status_code=400,
                detail="Shipping line name is required when paying the shipping line for a planned overhead.",
            )
        return pay_to_type, None, name

    if line.new_payee and line.new_payee.payee_name.strip():
        payee = resolve_payee_for_booking(
            db,
            new_payee=line.new_payee.model_dump(exclude_none=True),
            created_by="final_quote",
        )
        if payee:
            return pay_to_type, payee.id, payee.payee_name
    if line.payee_id:
        payee = resolve_payee_for_booking(db, payee_id=line.payee_id)
        if payee:
            return pay_to_type, payee.id, payee.payee_name
        raise HTTPException(status_code=400, detail="Selected payee was not found.")

    raise HTTPException(
        status_code=400,
        detail="Select a payee or add a new payee for each planned overhead.",
    )


def sync_planned_overheads(
    db: Session,
    final: FinalQuote,
    lines: Optional[List[FinalQuoteOverheadPlan]],
) -> None:
    """
    Replace planned overhead rows for this final quote when `lines` is not None.
    Creates/updates linked overhead_payments (to_be_booked); payments/UTR stay in Finance.
    """
    if lines is None:
        return

    existing = (
        db.query(FinalQuoteOverhead)
        .filter(FinalQuoteOverhead.final_quote_id == final.id)
        .all()
    )
    existing_by_id = {row.id: row for row in existing}
    keep_ids: Set[int] = set()

    for sort_idx, line in enumerate(lines):
        cost_impact = line.cost_impact or "add_to_shipping_line"
        if cost_impact not in ("add_to_shipping_line", "deduct_from_client"):
            raise HTTPException(status_code=400, detail="Invalid overhead side (cost_impact).")

        overhead_name = _resolve_overhead_name(db, line)
        _validate_plan_line(db, final.enquiry_id, line, overhead_name)
        pay_to_type, payee_id, payee_name = _resolve_pay_recipient(db, line, final)

        plan_row: Optional[FinalQuoteOverhead] = None
        if line.id and line.id in existing_by_id:
            plan_row = existing_by_id[line.id]
            keep_ids.add(plan_row.id)

        overhead_id = line.overhead_id if line.overhead_id else None

        if plan_row is None:
            plan_row = FinalQuoteOverhead(
                final_quote_id=final.id,
                enquiry_id=final.enquiry_id,
                overhead_id=overhead_id,
                overhead_name=overhead_name,
                cost_impact=cost_impact,
                amount=line.amount,
                currency=(line.currency or "INR").upper(),
                description=line.description,
                sort_order=sort_idx,
                pay_to_type=pay_to_type,
                payee_id=payee_id,
                payee_name=payee_name,
            )
            db.add(plan_row)
            db.flush()
            keep_ids.add(plan_row.id)
        else:
            plan_row.overhead_id = overhead_id
            plan_row.overhead_name = overhead_name
            plan_row.cost_impact = cost_impact
            plan_row.amount = line.amount
            plan_row.currency = (line.currency or "INR").upper()
            plan_row.description = line.description
            plan_row.sort_order = sort_idx
            plan_row.pay_to_type = pay_to_type
            plan_row.payee_id = payee_id
            plan_row.payee_name = payee_name

        payment = None
        if plan_row.overhead_payment_id:
            payment = (
                db.query(OverheadPayment)
                .filter(OverheadPayment.id == plan_row.overhead_payment_id)
                .first()
            )

        if payment is None:
            payment = _find_unlinked_editable_payment(
                db,
                final.enquiry_id,
                overhead_id=overhead_id,
                overhead_name=overhead_name,
                cost_impact=cost_impact,
            )
        if payment is None:
            payment = OverheadPayment(
                enquiry_id=final.enquiry_id,
                overhead_id=overhead_id,
                overhead_name=overhead_name,
                pay_to_type=pay_to_type,
                cost_impact=cost_impact,
                payee_id=payee_id,
                payee_name=payee_name,
                description=line.description,
                amount=line.amount,
                currency=(line.currency or "INR").upper(),
                status="to_be_booked",
                created_by="final_quote",
            )
            db.add(payment)
            db.flush()
        elif _payment_is_editable(payment):
            payment.overhead_id = overhead_id
            payment.overhead_name = overhead_name
            payment.cost_impact = cost_impact
            payment.amount = line.amount
            payment.currency = (line.currency or "INR").upper()
            payment.description = line.description
            payment.pay_to_type = pay_to_type
            payment.payee_id = payee_id
            payment.payee_name = payee_name
        else:
            logger.info(
                "Skipped updating overhead payment id=%s (already booked/paid) for final quote overhead id=%s",
                payment.id,
                plan_row.id,
            )
        plan_row.overhead_payment_id = payment.id

    for row in existing:
        if row.id in keep_ids:
            continue
        payment = None
        if row.overhead_payment_id:
            payment = (
                db.query(OverheadPayment)
                .filter(OverheadPayment.id == row.overhead_payment_id)
                .first()
            )
        if payment and _payment_is_editable(payment):
            db.delete(payment)
        elif payment:
            plan_row_payment = row.overhead_payment_id
            logger.info(
                "Keeping overhead payment id=%s after plan row id=%s removed (not editable)",
                plan_row_payment,
                row.id,
            )
            row.overhead_payment_id = None
        db.delete(row)

    sync_enquiry_economics(db, final.enquiry_id, commit=False)