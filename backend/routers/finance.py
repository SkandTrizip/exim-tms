from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from backend.routers.auth import require_user
from backend.models.user import User
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.models.finance import ShippingPayment, OverheadPayment
from backend.models.final_quote_overhead import FinalQuoteOverhead
from backend.services.final_quote_overhead_service import overhead_payment_is_editable
from backend.models.shipment_status import ShipmentStatus
from backend.models.overhead import Overhead
from backend.models.payee import Payee
from backend.models.enquiry_economics import EnquiryEconomics
from backend.models.enquiry import Enquiry
from backend.services.enquiry_economics_service import (
    sync_enquiry_economics,
    serialize_overhead_payment,
    _overhead_conversion_rate,
)
from backend.services.payee_service import resolve_payee_for_booking
from pydantic import BaseModel
from typing import List, Literal, Optional, Union
from datetime import date, datetime
from backend.config import ZOHO_AUTO_BOOK_BILLS, ZOHO_PAYABLES_ENABLED
from backend.services.zoho_background import (
    push_overhead_payment_bill_async,
    push_shipping_payment_bill_async,
)
from backend.utils.logger import logger


def _resync_economics(db: Session, enquiry_id: int) -> None:
    """Refresh enquiry_economics after an overhead change; never break the request."""
    try:
        db.expire_all()
        sync_enquiry_economics(db, enquiry_id, commit=True)
    except Exception:
        logger.exception("Failed to resync enquiry economics for enquiry %s", enquiry_id)

router = APIRouter(prefix="/finance", tags=["Finance"])

class ShippingPaymentCreate(BaseModel):
    enquiry_id: int
    # DB column is text[]; accept either a single UTR or a list for compatibility.
    utr_number: Union[str, List[str]]
    # DB column is date[]; accept either a single date or a list for compatibility.
    payment_date: Union[date, List[date]]
    amount: float
    currency: Optional[str] = "INR"
    description: Optional[str] = None
    payment_type: Optional[str] = "Main"
    vendor_bill_number: Optional[str] = None

@router.post("/shipping-payment")
def record_shipping_payment(
    payment: ShippingPaymentCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    utr_values = payment.utr_number if isinstance(payment.utr_number, list) else [payment.utr_number]
    payment_dates = payment.payment_date if isinstance(payment.payment_date, list) else [payment.payment_date]
    payload = payment.model_dump()
    payload["utr_number"] = utr_values
    payload["payment_date"] = payment_dates

    # Match existing row when any submitted UTR is already stored for this enquiry
    existing = None
    if utr_values:
        existing = (
            db.query(ShippingPayment)
            .filter(
                ShippingPayment.enquiry_id == payment.enquiry_id,
                ShippingPayment.utr_number.overlap(utr_values),
            )
            .first()
        )

    saved_payment = existing
    if existing:
        logger.info(
            "Updating shipping payment %s for enquiry %s: amount %s -> %s, UTRs %s -> %s",
            existing.id,
            payment.enquiry_id,
            existing.amount,
            payment.amount,
            existing.utr_number,
            utr_values,
        )
        existing.utr_number = utr_values
        existing.payment_date = payment_dates
        existing.amount = payment.amount
        existing.currency = payment.currency
        existing.description = payment.description
        existing.payment_type = payment.payment_type
        existing.vendor_bill_number = payment.vendor_bill_number
    else:
        logger.info(
            "Recording new shipping payment for enquiry %s (UTRs: %s)",
            payment.enquiry_id,
            ", ".join(utr_values),
        )
        saved_payment = ShippingPayment(**payload)
        db.add(saved_payment)
    
    # Also update shipment status to reflect payment done (at least one main payment)
    status = db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == payment.enquiry_id).first()
    if not status:
        status = ShipmentStatus(enquiry_id=payment.enquiry_id)
        db.add(status)
    
    # Mark shipping-line payment complete whenever a UTR is recorded.
    status.pay_line = datetime.now()
    
    db.commit()
    if saved_payment:
        db.refresh(saved_payment)
        if ZOHO_AUTO_BOOK_BILLS and saved_payment.id:
            background_tasks.add_task(push_shipping_payment_bill_async, saved_payment.id)
    return {"message": "Payment recorded successfully"}

@router.get("/shipping-payment/{enquiry_id}")
def get_shipping_payments(enquiry_id: int, db: Session = Depends(get_db)):
    payments = db.query(ShippingPayment).filter(ShippingPayment.enquiry_id == enquiry_id).all()
    return payments


# ── Overhead payments (intermittent charges booked against a shipment) ─────────

class NewPayeeInline(BaseModel):
    payee_name: str
    payee_type: Optional[str] = "Company"
    gst_number: Optional[str] = None
    pan_number: Optional[str] = None
    contact_person: Optional[str] = None
    contact_number: Optional[str] = None
    email: Optional[str] = None
    address: Optional[str] = None
    beneficiary_name: Optional[str] = None
    account_number: Optional[str] = None
    ifsc_code: Optional[str] = None
    bank: Optional[str] = None
    bank_branch: Optional[str] = None


class OverheadPaymentCreate(BaseModel):
    enquiry_id: int
    overhead_id: Optional[int] = None
    overhead_name: Optional[str] = None
    # Who the overhead is paid/billed to: "shipping_line" or "payee"
    pay_to_type: Optional[str] = "payee"
    # Display name for the recipient (used when pay_to_type == "shipping_line").
    pay_to_name: Optional[str] = None
    # Economic treatment: "add_to_shipping_line" or "deduct_from_client"
    cost_impact: Optional[str] = "add_to_shipping_line"
    # Either reference an existing payee or supply a new one to create inline.
    payee_id: Optional[int] = None
    new_payee: Optional[NewPayeeInline] = None
    description: Optional[str] = None
    amount: float
    currency: Optional[str] = "INR"
    status: Optional[str] = "to_be_booked"
    utr_number: Optional[str] = None
    payment_date: Optional[date] = None
    created_by: Optional[str] = None


class OverheadPaymentBook(BaseModel):
    utr_number: Optional[str] = None
    payment_date: Optional[date] = None
    status: Literal["booked", "paid"] = "paid"


class OverheadPaymentUpdate(BaseModel):
    overhead_id: Optional[int] = None
    overhead_name: Optional[str] = None
    pay_to_type: Optional[str] = None
    pay_to_name: Optional[str] = None
    cost_impact: Optional[str] = None
    payee_id: Optional[int] = None
    new_payee: Optional[NewPayeeInline] = None
    description: Optional[str] = None
    amount: Optional[float] = None
    currency: Optional[str] = None


def _resolve_payee(db: Session, payment: "OverheadPaymentCreate") -> "Payee | None":
    if payment.new_payee and payment.new_payee.payee_name:
        return resolve_payee_for_booking(
            db,
            new_payee=payment.new_payee.model_dump(exclude_none=True),
            created_by=payment.created_by or "finance",
        )
    if payment.payee_id:
        return resolve_payee_for_booking(db, payee_id=payment.payee_id)
    return None


@router.post("/overhead-payment")
def create_overhead_payment(payment: OverheadPaymentCreate, db: Session = Depends(get_db)):
    # Overheads can only be booked against an enquiry that already exists in
    # enquiry_economics, i.e. after its final quote has been submitted.
    economics = (
        db.query(EnquiryEconomics)
        .filter(EnquiryEconomics.enquiry_id == payment.enquiry_id)
        .first()
    )
    if economics is None:
        raise HTTPException(
            status_code=400,
            detail="Final quote must be submitted for this job before adding overheads.",
        )

    currency = (payment.currency or "INR").upper()
    cost_impact = payment.cost_impact or "add_to_shipping_line"
    if currency != "INR":
        roe = _overhead_conversion_rate(db, payment.enquiry_id, cost_impact)
        if roe is None or roe <= 0:
            rate_label = (
                "client (Cl. Ex.) rate"
                if cost_impact == "deduct_from_client"
                else "shipping-line exchange rate"
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot book {currency} overhead — Ocean Freight {rate_label} "
                    "not found on the final quote for this job."
                ),
            )

    overhead_name = payment.overhead_name
    if payment.overhead_id and not overhead_name:
        ov = db.query(Overhead).filter(Overhead.id == payment.overhead_id).first()
        overhead_name = ov.overhead_name if ov else None

    pay_to_type = payment.pay_to_type or "payee"
    if pay_to_type == "shipping_line":
        payee_id = None
        payee_name = payment.pay_to_name
    else:
        payee = _resolve_payee(db, payment)
        payee_id = payee.id if payee else None
        payee_name = payee.payee_name if payee else payment.pay_to_name

    record = OverheadPayment(
        enquiry_id=payment.enquiry_id,
        overhead_id=payment.overhead_id,
        overhead_name=overhead_name,
        pay_to_type=pay_to_type,
        cost_impact=payment.cost_impact or "add_to_shipping_line",
        payee_id=payee_id,
        payee_name=payee_name,
        description=payment.description,
        amount=payment.amount,
        currency=payment.currency or "INR",
        status=payment.status or "to_be_booked",
        utr_number=payment.utr_number,
        payment_date=payment.payment_date,
        created_by=payment.created_by,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    logger.info(
        "Recorded overhead payment id=%s enquiry=%s overhead=%s payee=%s amount=%s impact=%s",
        record.id, record.enquiry_id, record.overhead_name, record.payee_name, record.amount, record.cost_impact,
    )
    _resync_economics(db, record.enquiry_id)
    return serialize_overhead_payment(db, record)


@router.get("/overhead-payment/by-overhead/{overhead_id}")
def get_overhead_payments_by_overhead(overhead_id: int, db: Session = Depends(get_db)):
    """Finance bookings linked to an overhead master (job, payee, cost treatment)."""
    rows = (
        db.query(OverheadPayment)
        .filter(OverheadPayment.overhead_id == overhead_id)
        .order_by(OverheadPayment.created_at.desc())
        .all()
    )
    enquiry_ids = {r.enquiry_id for r in rows}
    enquiries = {}
    if enquiry_ids:
        for enq in db.query(Enquiry).filter(Enquiry.id.in_(enquiry_ids)).all():
            enquiries[enq.id] = enq
    result = []
    for row in rows:
        payload = serialize_overhead_payment(db, row)
        enq = enquiries.get(row.enquiry_id)
        if enq:
            payload["enquiry_number"] = enq.enquiry_number
            payload["client_name"] = enq.client_name
        result.append(payload)
    return result


@router.get("/overhead-payment/{enquiry_id}")
def get_overhead_payments(enquiry_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(OverheadPayment)
        .filter(OverheadPayment.enquiry_id == enquiry_id)
        .order_by(OverheadPayment.created_at)
        .all()
    )
    return [serialize_overhead_payment(db, row) for row in rows]


@router.patch("/overhead-payment/{id}")
def update_overhead_payment(
    id: int,
    data: OverheadPaymentUpdate,
    db: Session = Depends(get_db),
):
    record = db.query(OverheadPayment).filter(OverheadPayment.id == id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Overhead payment not found")
    if not overhead_payment_is_editable(record):
        raise HTTPException(
            status_code=400,
            detail="Cannot change this overhead — it is already booked or paid.",
        )

    cost_impact = data.cost_impact if data.cost_impact is not None else record.cost_impact
    currency = (
        (data.currency or record.currency or "INR").upper()
        if data.currency is not None or record.currency
        else "INR"
    )
    amount = data.amount if data.amount is not None else record.amount
    if amount is not None and amount <= 0:
        raise HTTPException(status_code=400, detail="Amount must be greater than zero.")

    if currency != "INR":
        roe = _overhead_conversion_rate(db, record.enquiry_id, cost_impact or "add_to_shipping_line")
        if roe is None or roe <= 0:
            rate_label = (
                "client (Cl. Ex.) rate"
                if cost_impact == "deduct_from_client"
                else "shipping-line exchange rate"
            )
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Cannot use {currency} — Ocean Freight {rate_label} "
                    "not found on the final quote for this job."
                ),
            )

    if data.overhead_name is not None:
        record.overhead_name = data.overhead_name
    if data.overhead_id is not None:
        record.overhead_id = data.overhead_id
    if data.cost_impact is not None:
        record.cost_impact = data.cost_impact
    if data.description is not None:
        record.description = data.description
    if data.amount is not None:
        record.amount = data.amount
    if data.currency is not None:
        record.currency = currency

    pay_to_type = data.pay_to_type or record.pay_to_type or "payee"
    if data.pay_to_type is not None or data.payee_id is not None or data.new_payee is not None or data.pay_to_name is not None:
        if pay_to_type == "shipping_line":
            record.pay_to_type = "shipping_line"
            record.payee_id = None
            record.payee_name = data.pay_to_name if data.pay_to_name is not None else record.payee_name
        else:
            stub = OverheadPaymentCreate(
                enquiry_id=record.enquiry_id,
                amount=amount or record.amount or 0,
                payee_id=data.payee_id if data.payee_id is not None else record.payee_id,
                new_payee=data.new_payee,
                created_by="finance",
            )
            payee = _resolve_payee(db, stub) if (data.new_payee or data.payee_id) else None
            record.pay_to_type = "payee"
            if payee:
                record.payee_id = payee.id
                record.payee_name = payee.payee_name
            elif data.pay_to_name is not None:
                record.payee_name = data.pay_to_name

    plan = (
        db.query(FinalQuoteOverhead)
        .filter(FinalQuoteOverhead.overhead_payment_id == record.id)
        .first()
    )
    if plan:
        if data.overhead_id is not None:
            plan.overhead_id = data.overhead_id
        if data.overhead_name is not None:
            plan.overhead_name = record.overhead_name
        if data.cost_impact is not None:
            plan.cost_impact = record.cost_impact
        if data.amount is not None:
            plan.amount = record.amount
        if data.currency is not None:
            plan.currency = record.currency
        if data.description is not None:
            plan.description = record.description
        if data.pay_to_type is not None:
            plan.pay_to_type = record.pay_to_type
        if record.payee_id is not None:
            plan.payee_id = record.payee_id
        if record.payee_name is not None:
            plan.payee_name = record.payee_name

    db.commit()
    db.refresh(record)
    _resync_economics(db, record.enquiry_id)
    return serialize_overhead_payment(db, record)


@router.patch("/overhead-payment/{id}/book")
def book_overhead_payment(
    id: int,
    data: OverheadPaymentBook,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    record = db.query(OverheadPayment).filter(OverheadPayment.id == id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Overhead payment not found")
    if (record.status or "").lower() == "paid":
        raise HTTPException(
            status_code=403,
            detail="This overhead is already paid, so its payment details are locked.",
        )
    if data.utr_number is not None:
        record.utr_number = data.utr_number
    if data.payment_date is not None:
        record.payment_date = data.payment_date
    record.status = data.status
    db.commit()
    db.refresh(record)
    _resync_economics(db, record.enquiry_id)
    if ZOHO_AUTO_BOOK_BILLS and data.status in ("paid", "booked"):
        background_tasks.add_task(push_overhead_payment_bill_async, record.id)
    return serialize_overhead_payment(db, record)


@router.delete("/overhead-payment/{id}")
def delete_overhead_payment(
    id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(require_user),
):
    record = db.query(OverheadPayment).filter(OverheadPayment.id == id).first()
    if not record:
        raise HTTPException(status_code=404, detail="Overhead payment not found")
    if not overhead_payment_is_editable(record):
        raise HTTPException(
            status_code=403,
            detail="Cannot delete this overhead — it is already booked or paid.",
        )
    enquiry_id = record.enquiry_id
    db.delete(record)
    db.commit()
    logger.info(
        "Deleted overhead payment %s enquiry %s by %s",
        id,
        enquiry_id,
        current_user.username,
    )
    _resync_economics(db, enquiry_id)
    return {"message": "Overhead payment deleted"}
