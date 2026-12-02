"""Push TMS payables (shipping / overhead) to Zoho Books as Bills."""

from __future__ import annotations

import datetime
from typing import Literal, Optional, Tuple

from sqlalchemy.orm import Session

from backend.models.enquiry import Enquiry
from backend.models.finance import OverheadPayment, ShippingPayment
from backend.models.payee import Payee
from backend.models.quote import Quote
from backend.services import zoho_books_client
from backend.services.enquiry_economics_service import overhead_amount_inr
from backend.services.zoho_token_service import zoho_is_configured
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
    quote = (
        db.query(Quote)
        .filter(Quote.enquiry_id == enquiry_id, Quote.status == "accepted")
        .order_by(Quote.id.desc())
        .first()
    )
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
    ref = f"TMS-SP-{row.id}"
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
    notes = f"Atlas TMS shipping payment id={row.id} · {job_no} · Vendor: {vendor_name}"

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