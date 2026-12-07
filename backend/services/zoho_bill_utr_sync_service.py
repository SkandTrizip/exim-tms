"""Pull vendor payment references (UTR) from Zoho Books into TMS payables."""

from __future__ import annotations

import datetime
from dataclasses import dataclass, field
from datetime import date
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from backend.models.finance import OverheadPayment, ShippingPayment
from backend.models.shipment_status import ShipmentStatus
from backend.services import zoho_books_client
from backend.services.zoho_token_service import zoho_is_configured, zoho_payables_enabled
from backend.utils.logger import logger


@dataclass
class UtrSyncRowResult:
    payable_type: str
    payable_id: int
    updated: bool = False
    utr_values: List[str] = field(default_factory=list)
    message: str = ""


@dataclass
class UtrSyncBatchResult:
    scanned: int = 0
    updated: int = 0
    unchanged: int = 0
    errors: List[Dict[str, Any]] = field(default_factory=list)
    rows: List[UtrSyncRowResult] = field(default_factory=list)


def _parse_zoho_date(value: Optional[str]) -> Optional[date]:
    if not value:
        return None
    try:
        return date.fromisoformat(str(value).strip()[:10])
    except ValueError:
        return None


def _payment_utr(payment: Dict[str, Any]) -> str:
    """Best-effort bank / UTR reference from a Zoho bill payment line."""
    for key in ("reference_number", "payment_number"):
        raw = payment.get(key)
        if raw is None:
            continue
        text = str(raw).strip()
        if text:
            return text
    return ""


def _fetch_bill_payments(bill_id: str) -> List[Dict[str, Any]]:
    data = zoho_books_client.get_bill_payments(bill_id)
    return list(data.get("payments") or [])


def merge_shipping_utrs(
    existing_utrs: Optional[Sequence[str]],
    existing_dates: Optional[Sequence[date]],
    zoho_payments: List[Dict[str, Any]],
) -> Tuple[List[str], List[date], bool]:
    """Merge Zoho payment refs into shipping_payment text[] / date[] columns."""
    utrs: List[str] = [u.strip() for u in (existing_utrs or []) if u and str(u).strip()]
    dates: List[date] = list(existing_dates or [])
    while len(dates) < len(utrs):
        dates.append(dates[-1] if dates else date.today())
    changed = False

    for payment in zoho_payments:
        utr = _payment_utr(payment)
        if not utr:
            continue
        pay_date = _parse_zoho_date(payment.get("date"))
        if utr in utrs:
            idx = utrs.index(utr)
            if pay_date and idx < len(dates) and dates[idx] != pay_date:
                dates[idx] = pay_date
                changed = True
            continue
        utrs.append(utr)
        dates.append(pay_date or date.today())
        changed = True

    return utrs, dates, changed


def merge_overhead_utr(
    existing_utr: Optional[str],
    existing_date: Optional[date],
    zoho_payments: List[Dict[str, Any]],
) -> Tuple[Optional[str], Optional[date], bool]:
    refs: List[str] = []
    if existing_utr and str(existing_utr).strip():
        refs = [p.strip() for p in str(existing_utr).split(",") if p.strip()]

    primary_date = existing_date
    changed = False

    for payment in zoho_payments:
        utr = _payment_utr(payment)
        if not utr:
            continue
        pay_date = _parse_zoho_date(payment.get("date"))
        if utr not in refs:
            refs.append(utr)
            changed = True
        if pay_date and (primary_date is None or pay_date != primary_date):
            primary_date = pay_date
            changed = True

    if not refs:
        return existing_utr, existing_date, False
    merged = ", ".join(refs)
    if merged != (existing_utr or "").strip():
        changed = True
    return merged, primary_date, changed


def sync_shipping_payment_utr_from_zoho(db: Session, payment_id: int) -> UtrSyncRowResult:
    if not zoho_payables_enabled():
        raise ValueError("Zoho payables integration is disabled.")
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")

    row = db.query(ShippingPayment).filter(ShippingPayment.id == payment_id).first()
    if not row:
        raise ValueError("Shipping payment not found")
    if not row.zoho_bill_id:
        raise ValueError("No Zoho bill linked — book the bill in Zoho first.")

    payments = _fetch_bill_payments(str(row.zoho_bill_id))
    if not payments:
        return UtrSyncRowResult(
            payable_type="shipping_payment",
            payable_id=row.id,
            updated=False,
            utr_values=list(row.utr_number or []),
            message="No payments recorded against this bill in Zoho yet.",
        )

    utrs, dates, changed = merge_shipping_utrs(row.utr_number, row.payment_date, payments)
    if changed:
        row.utr_number = utrs
        row.payment_date = dates
        row.zoho_utr_synced_at = datetime.datetime.utcnow()
        status = (
            db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == row.enquiry_id).first()
        )
        if not status:
            status = ShipmentStatus(enquiry_id=row.enquiry_id)
            db.add(status)
        if utrs and not status.pay_line:
            status.pay_line = datetime.datetime.now()
        db.commit()
        db.refresh(row)
        logger.info(
            "Zoho UTR synced shipping_payment id=%s utrs=%s",
            row.id,
            ", ".join(utrs),
        )

    return UtrSyncRowResult(
        payable_type="shipping_payment",
        payable_id=row.id,
        updated=changed,
        utr_values=utrs,
        message="UTR updated from Zoho." if changed else "UTR already up to date.",
    )


def sync_overhead_payment_utr_from_zoho(db: Session, overhead_payment_id: int) -> UtrSyncRowResult:
    if not zoho_payables_enabled():
        raise ValueError("Zoho payables integration is disabled.")
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")

    row = db.query(OverheadPayment).filter(OverheadPayment.id == overhead_payment_id).first()
    if not row:
        raise ValueError("Overhead payment not found")
    if not row.zoho_bill_id:
        raise ValueError("No Zoho bill linked — book the bill in Zoho first.")

    payments = _fetch_bill_payments(str(row.zoho_bill_id))
    if not payments:
        return UtrSyncRowResult(
            payable_type="overhead_payment",
            payable_id=row.id,
            updated=False,
            utr_values=[row.utr_number] if row.utr_number else [],
            message="No payments recorded against this bill in Zoho yet.",
        )

    utr, pay_date, changed = merge_overhead_utr(row.utr_number, row.payment_date, payments)
    if changed:
        row.utr_number = utr
        row.payment_date = pay_date
        row.zoho_utr_synced_at = datetime.datetime.utcnow()
        if utr and (row.status or "") in ("to_be_booked", "booked"):
            row.status = "paid"
        db.commit()
        db.refresh(row)
        logger.info("Zoho UTR synced overhead_payment id=%s utr=%s", row.id, utr)

    values = [utr] if utr else []
    return UtrSyncRowResult(
        payable_type="overhead_payment",
        payable_id=row.id,
        updated=changed,
        utr_values=values,
        message="UTR updated from Zoho." if changed else "UTR already up to date.",
    )


def sync_all_zoho_bill_utrs(db: Session, *, limit: int = 200) -> UtrSyncBatchResult:
    if not zoho_payables_enabled():
        raise ValueError("Zoho payables integration is disabled.")
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")

    shipping_rows = (
        db.query(ShippingPayment)
        .filter(
            ShippingPayment.zoho_bill_id.isnot(None),
            ShippingPayment.zoho_sync_status == "synced",
        )
        .order_by(ShippingPayment.id.desc())
        .limit(limit)
        .all()
    )
    overhead_rows = (
        db.query(OverheadPayment)
        .filter(
            OverheadPayment.zoho_bill_id.isnot(None),
            OverheadPayment.zoho_sync_status == "synced",
        )
        .order_by(OverheadPayment.id.desc())
        .limit(limit)
        .all()
    )

    result = UtrSyncBatchResult()
    for row in shipping_rows:
        result.scanned += 1
        try:
            row_result = sync_shipping_payment_utr_from_zoho(db, row.id)
            result.rows.append(row_result)
            if row_result.updated:
                result.updated += 1
            else:
                result.unchanged += 1
        except Exception as exc:
            logger.exception("Zoho UTR sync failed shipping_payment id=%s", row.id)
            result.errors.append(
                {"payable_type": "shipping_payment", "payable_id": row.id, "error": str(exc)}
            )

    for row in overhead_rows:
        result.scanned += 1
        try:
            row_result = sync_overhead_payment_utr_from_zoho(db, row.id)
            result.rows.append(row_result)
            if row_result.updated:
                result.updated += 1
            else:
                result.unchanged += 1
        except Exception as exc:
            logger.exception("Zoho UTR sync failed overhead_payment id=%s", row.id)
            result.errors.append(
                {"payable_type": "overhead_payment", "payable_id": row.id, "error": str(exc)}
            )

    return result