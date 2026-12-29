from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, Query
from sqlalchemy.orm import Session
from backend.database import get_db
from backend.models.enquiry import Enquiry
from backend.models.shipment_status import ShipmentStatus
from backend.models.client_master import ClientMaster
from backend.models.invoice import Invoice
from backend.services.invoice_service import (
    atlas_pending_invoice_number,
    is_atlas_pending_invoice_number,
    resolve_display_invoice_number,
)
from backend.services import invoice_quote_service
from backend.services import client_invoicing_service
from backend.services.enquiry_economics_service import iter_additional_invoice_charges
from pydantic import BaseModel

from reportlab.pdfgen import canvas
from reportlab.lib.pagesizes import letter, A4
from reportlab.lib import colors
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer, Image
from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
from reportlab.lib.units import inch, mm
import io
import datetime
import os
import uuid
from backend.utils.logger import logger
from backend.utils.hsn_sac import igst_percent_for_charge, resolve_hsn_sac
from backend.utils.zoho_charge_items import zoho_display_description as _zoho_display_description
from backend.utils.invoice_payment import is_payment_received
from backend.utils.invoice_bank import normalize_bank_account_key, pdf_bank_section_html
from backend.utils.pdf_text import pdf_paragraph_markup
from backend.config import ZOHO_AUTO_BOOK_INVOICES, ZOHO_RECEIVABLES_ENABLED
from backend.services.zoho_background import push_tms_invoice_to_zoho_async

router = APIRouter(prefix="/invoice", tags=["Invoice"])

from typing import Optional


def _client_rate_for_invoice(charge) -> Optional[float]:
    return invoice_quote_service.client_rate_for_invoice(charge)

class InvoiceCreate(BaseModel):
    enquiry_id: int
    invoice_number: Optional[str] = None
    invoice_date: datetime.date
    payment_due_date: datetime.date
    place_of_supply: str
    customer_invoice_no: Optional[str] = None
    irn: Optional[str] = None
    zoho_invoice_number: Optional[str] = None
    zoho_invoice_date: Optional[datetime.date] = None
    item_type: str = "all"
    currency_mode: Optional[str] = None
    usd_roe: Optional[float] = None
    additional_doc_id: Optional[int] = None
    remark: Optional[str] = None

class InvoicePayment(BaseModel):
    payment_date: datetime.date
    payment_type: str = "NEFT"
    payment_reference: Optional[str] = None
    received_amount: Optional[float] = None


def _reject_main_invoice_when_booking_cancelled(
    db: Session, enquiry_id: int, item_type: str
) -> None:
    from backend.services.enquiry_economics_service import is_booking_cancelled_for_enquiry

    it = (item_type or "all").strip().lower()
    if is_booking_cancelled_for_enquiry(db, enquiry_id) and it != "additional":
        raise HTTPException(
            status_code=400,
            detail=(
                "Booking is cancelled for this trip. Upload the charge under Tracking "
                "→ Additional invoices, then create an Additional Only tax invoice."
            ),
        )


@router.post("/record")
def record_invoice(
    invoice: InvoiceCreate,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
):
    logger.info(f"Recording invoice for enquiry ID {invoice.enquiry_id}")
    try:
        item_type = (invoice.item_type or "all").strip().lower()
        _reject_main_invoice_when_booking_cancelled(db, invoice.enquiry_id, item_type)
        is_additional = item_type == "additional"
        if is_additional and not invoice.additional_doc_id:
            raise HTTPException(status_code=400, detail="additional_doc_id is required for additional invoices")

        # Prevent duplicates:
        # - main invoice: only one per enquiry (item_type in {'all','main'})
        # - additional invoice: only one per enquiry per additional_doc_id
        if is_additional:
            existing = (
                db.query(Invoice.id, Invoice.invoice_number)
                .filter(
                    Invoice.enquiry_id == invoice.enquiry_id,
                    Invoice.item_type == "additional",
                    Invoice.additional_doc_id == invoice.additional_doc_id,
                )
                .first()
            )
            if existing:
                raise HTTPException(
                    status_code=400,
                    detail=f"Additional invoice already recorded for this job ({existing[1]})",
                )
        else:
            invoicing_type = client_invoicing_service.get_customer_invoicing_type_for_enquiry(
                db, invoice.enquiry_id
            )
            dual = client_invoicing_service.is_dual_usd_inr_invoicing(invoicing_type)
            currency_mode = (invoice.currency_mode or "inr").strip().lower()
            if dual:
                if currency_mode not in ("usd", "inr"):
                    raise HTTPException(
                        status_code=400,
                        detail="currency_mode must be 'usd' or 'inr' for dual-invoice clients",
                    )
            else:
                currency_mode = None

            q = db.query(Invoice.id, Invoice.invoice_number).filter(
                Invoice.enquiry_id == invoice.enquiry_id,
                Invoice.item_type.in_(["all", "main"]),
            )
            if dual:
                q = q.filter(Invoice.currency_mode == currency_mode)
            existing = q.first()
            if existing:
                label = f" ({currency_mode.upper()})" if dual else ""
                raise HTTPException(
                    status_code=400,
                    detail=f"Main invoice{label} already recorded for this job ({existing[1]})",
                )

        # Only pass fields that exist on the SQLAlchemy model.
        # This avoids 500s if the Pydantic schema has extra keys (e.g. `item_type`)
        # while the DB/model doesn't.
        allowed_fields = set(Invoice.__table__.columns.keys())
        payload = {k: v for k, v in invoice.dict().items() if k in allowed_fields}
        payload.pop("invoice_number", None)
        payload.pop("zoho_invoice_number", None)
        payload["item_type"] = item_type
        cm_saved = (payload.get("currency_mode") or "").strip().lower()
        payload["bank_account"] = (
            "usd" if cm_saved == "usd" else normalize_bank_account_key(None)
        )
        if not is_additional:
            invoicing_type = client_invoicing_service.get_customer_invoicing_type_for_enquiry(
                db, invoice.enquiry_id
            )
            if client_invoicing_service.is_dual_usd_inr_invoicing(invoicing_type):
                cm = (invoice.currency_mode or "inr").strip().lower()
                payload["currency_mode"] = cm if cm in ("usd", "inr") else "inr"
                if not payload.get("remark"):
                    payload["remark"] = (
                        "USD invoice (USD charge lines only)"
                        if payload["currency_mode"] == "usd"
                        else "INR invoice (INR charge lines only)"
                    )
            else:
                payload["currency_mode"] = None
        if not payload.get("remark"):
            payload["remark"] = "Additional invoice" if is_additional else "Main invoice"

        # Persist manual USD ROE with the recorded invoice (never live API).
        if payload.get("currency_mode") == "usd":
            try:
                roe_val = float(invoice.usd_roe) if invoice.usd_roe is not None else 0.0
            except (TypeError, ValueError):
                roe_val = 0.0
            if roe_val <= 0:
                raise HTTPException(
                    status_code=400,
                    detail="USD ROE is required when recording a USD invoice",
                )
            payload["usd_roe"] = round(roe_val, 2)
        else:
            payload["usd_roe"] = None

        new_invoice = Invoice(**payload)
        if not (new_invoice.invoice_number or "").strip():
            new_invoice.invoice_number = f"__allocating__{uuid.uuid4().hex}"
        db.add(new_invoice)
        db.flush()
        if str(new_invoice.invoice_number or "").startswith("__allocating__"):
            new_invoice.invoice_number = atlas_pending_invoice_number(new_invoice.id)

        status = db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == invoice.enquiry_id).first()
        if not status:
            status = ShipmentStatus(enquiry_id=invoice.enquiry_id)
            db.add(status)
        status.inv_raised = datetime.datetime.now()

        if ZOHO_RECEIVABLES_ENABLED and ZOHO_AUTO_BOOK_INVOICES:
            new_invoice.zoho_sync_status = "queued"

        db.commit()
        db.refresh(new_invoice)
        if (
            ZOHO_RECEIVABLES_ENABLED
            and ZOHO_AUTO_BOOK_INVOICES
            and new_invoice.id
        ):
            background_tasks.add_task(push_tms_invoice_to_zoho_async, new_invoice.id)
        display_number = resolve_display_invoice_number(
            invoice_number=new_invoice.invoice_number,
            zoho_invoice_number=new_invoice.zoho_invoice_number,
            zoho_books_invoice_id=new_invoice.zoho_books_invoice_id,
        )
        logger.info(
            "Successfully recorded invoice id=%s number=%s",
            new_invoice.id,
            new_invoice.invoice_number,
        )
        return {
            "message": "Invoice recorded successfully",
            "id": new_invoice.id,
            "invoice_number": display_number,
            "invoice_number_pending_zoho": is_atlas_pending_invoice_number(
                new_invoice.invoice_number
            ),
            "zoho_book_queued": bool(
                ZOHO_RECEIVABLES_ENABLED and ZOHO_AUTO_BOOK_INVOICES
            ),
            "zoho_sync_status": new_invoice.zoho_sync_status,
        }
    except HTTPException:
        raise
    except Exception as e:
        db.rollback()
        logger.exception(
            "Error recording invoice",
            extra={"enquiry_id": invoice.enquiry_id, "invoice_number": invoice.invoice_number},
        )
        # Return JSON error (so the frontend doesn't fail JSON.parse on plain-text 500 responses)
        raise HTTPException(status_code=500, detail=str(e))

@router.get("/details/{enquiry_id}")
def get_invoice_details(
    enquiry_id: int,
    item_type: str = Query("all"),
    currency_mode: Optional[str] = Query(None),
    additional_doc_id: Optional[int] = Query(None),
    db: Session = Depends(get_db),
):
    it = (item_type or "all").strip().lower()
    if it == "additional":
        # Require a specific additional doc — otherwise callers can accidentally
        # prefill from another additional invoice (or worse, main invoice UI state).
        if additional_doc_id is None:
            return None
        invoice = (
            db.query(Invoice)
            .filter(
                Invoice.enquiry_id == enquiry_id,
                Invoice.item_type == "additional",
                Invoice.additional_doc_id == additional_doc_id,
            )
            .order_by(Invoice.id.desc())
            .first()
        )
    else:
        q = db.query(Invoice).filter(
            Invoice.enquiry_id == enquiry_id,
            Invoice.item_type.in_(["all", "main"]),
        )
        cm = (currency_mode or "").strip().lower()
        if cm in ("usd", "inr"):
            q = q.filter(Invoice.currency_mode == cm)
        invoice = q.order_by(Invoice.id.desc()).first()
    if not invoice:
        # Return empty or 404? 
        # Better to return null so frontend knows to show empty form
        return None
    display_no = resolve_display_invoice_number(
        invoice_number=invoice.invoice_number,
        zoho_invoice_number=invoice.zoho_invoice_number,
        zoho_books_invoice_id=invoice.zoho_books_invoice_id,
    )
    return {
        "id": invoice.id,
        "enquiry_id": invoice.enquiry_id,
        "invoice_number": display_no,
        "invoice_number_pending_zoho": is_atlas_pending_invoice_number(invoice.invoice_number),
        "customer_invoice_no": invoice.customer_invoice_no,
        "invoice_date": invoice.invoice_date,
        "place_of_supply": invoice.place_of_supply,
        "payment_due_date": invoice.payment_due_date,
        "irn": invoice.irn,
        "zoho_invoice_number": invoice.zoho_invoice_number,
        "zoho_invoice_date": invoice.zoho_invoice_date,
        "zoho_books_invoice_id": invoice.zoho_books_invoice_id,
        "zoho_sync_status": invoice.zoho_sync_status,
        "zoho_sync_error": invoice.zoho_sync_error,
        "item_type": invoice.item_type,
        "currency_mode": invoice.currency_mode,
        "usd_roe": invoice.usd_roe,
        "additional_doc_id": invoice.additional_doc_id,
        "remark": invoice.remark,
    }


def _client_gst_applicable_for_enquiry(db: Session, enquiry_id: int) -> bool:
    from backend.models.enquiry import Enquiry
    from backend.models.client_origin import ClientOrigin
    from backend.models.client_master import ClientMaster
    from backend.utils.client_utils import strip_branch_suffix

    enquiry = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if not enquiry:
        return True
    base = strip_branch_suffix(enquiry.client_name)
    origin = db.query(ClientOrigin).filter(ClientOrigin.unique_client_name == base).first()
    if not origin:
        return True
    master = (
        db.query(ClientMaster)
        .filter(
            ClientMaster.origin_id == origin.id,
            ClientMaster.client_name == enquiry.client_name,
        )
        .first()
    )
    if not master:
        master = db.query(ClientMaster).filter(ClientMaster.origin_id == origin.id).first()
    return True if master is None else (master.gst_applicable is not False)


def _invoice_line_calc_fields(
    *,
    usd_line_invoice: bool,
    line_currency: str,
    fx_amount: float,
    roe: Optional[float],
    taxable_amt: float,
) -> dict:
    """USD × ROE = INR so users can see how taxable amount was derived."""
    curr = (line_currency or "INR").upper()
    fx = round(float(fx_amount or 0), 2)
    taxable = round(float(taxable_amt or 0), 2)
    try:
        roe_val = float(roe) if roe is not None else None
    except (TypeError, ValueError):
        roe_val = None
    calc_label = None
    if curr != "INR" and fx > 0 and roe_val and roe_val > 0:
        inr_equiv = round(fx * roe_val, 2) if usd_line_invoice else taxable
        calc_label = f"{curr} {fx:,.2f} × {roe_val:.2f} = ₹{inr_equiv:,.2f}"
    return {
        "fx_currency": curr,
        "fx_amount": fx,
        "roe": round(roe_val, 4) if roe_val and roe_val > 0 else None,
        "calc_label": calc_label,
    }


def _load_additional_invoice_docs(
    db: Session,
    enquiry_id: int,
    *,
    item_type: str,
    additional_doc_id: Optional[int],
):
    from backend.models.document import ShipmentDocument

    it_norm = (item_type or "all").strip().lower()
    if it_norm not in ("all", "additional"):
        return []
    docs = (
        db.query(ShipmentDocument)
        .filter(
            ShipmentDocument.enquiry_id == enquiry_id,
            ShipmentDocument.document_type == "additionalInvoice",
        )
        .all()
    )
    if it_norm == "additional" and additional_doc_id is not None:
        return [d for d in docs if int(d.id) == int(additional_doc_id)]
    if it_norm == "additional":
        return []
    return docs


def _additional_docs_billing_currency(docs) -> Optional[str]:
    """Single currency across additional-invoice charges, else None."""
    found: list[str] = []
    for doc in docs or []:
        for charge in iter_additional_invoice_charges(getattr(doc, "metadata_info", None)):
            found.append((charge.get("currency") or "INR").upper())
    uniq = {c for c in found if c}
    if len(uniq) == 1:
        return uniq.pop()
    return None


def _zoho_preview_rate_currency(
    *,
    usd_line_invoice: bool,
    unit_rate_foreign: float,
    taxable_amt: float,
    quantity: float,
    currency_label: str,
) -> tuple[float, str]:
    """
    Zoho Books line rate matches invoice currency.
    INR invoices: rate is INR per unit (taxable / qty), not the quote USD rate.
    """
    if usd_line_invoice:
        return round(unit_rate_foreign, 2), currency_label
    qty = float(quantity or 0)
    divisor = qty if qty > 0 else 1.0
    return round(taxable_amt / divisor, 2), currency_label


def build_zoho_booking_preview(
    db: Session,
    enquiry_id: int,
    *,
    item_type: str = "all",
    currency_mode: Optional[str] = None,
    additional_doc_id: Optional[int] = None,
    usd_roe: Optional[float] = None,
) -> dict:
    """Mirrors tax-invoice PDF line math for Create Invoice / Zoho display."""
    it_norm = (item_type or "all").strip().lower()
    if it_norm != "additional":
        _reject_main_invoice_when_booking_cancelled(db, enquiry_id, it_norm)

    containers, source = invoice_quote_service.get_invoice_charge_containers(db, enquiry_id)
    if not source and it_norm != "additional":
        raise HTTPException(status_code=404, detail="No quote found for this enquiry")

    invoicing_type = client_invoicing_service.get_customer_invoicing_type_for_enquiry(
        db, enquiry_id
    )
    dual_split = client_invoicing_service.is_dual_usd_inr_invoicing(invoicing_type)
    invoice_currency_bucket = (currency_mode or "inr").strip().lower()
    if invoice_currency_bucket not in ("usd", "inr"):
        invoice_currency_bucket = "inr"
    apply_line_currency_split = dual_split and it_norm in ("all", "main")
    if not apply_line_currency_split:
        invoice_currency_bucket = None
    usd_line_invoice = invoice_currency_bucket == "usd"
    additional_docs = _load_additional_invoice_docs(
        db, enquiry_id, item_type=it_norm, additional_doc_id=additional_doc_id
    )
    add_billing_curr = (
        _additional_docs_billing_currency(additional_docs)
        if it_norm == "additional"
        else None
    )
    bill_additional_in_fx = bool(
        it_norm == "additional" and add_billing_curr and add_billing_curr != "INR"
    )
    if bill_additional_in_fx:
        usd_line_invoice = add_billing_curr == "USD"

    recorded_usd_roe: Optional[float] = None
    if usd_line_invoice and not bill_additional_in_fx:
        if usd_roe is not None:
            try:
                val = float(usd_roe)
            except (TypeError, ValueError):
                val = 0.0
            if val > 0:
                recorded_usd_roe = round(val, 2)
        if recorded_usd_roe is None:
            return {
                "source": source,
                "roe_required": True,
                "currency_label": "USD",
                "gst_applicable": _client_gst_applicable_for_enquiry(db, enquiry_id),
                "lines": [],
                "totals": {"taxable": 0.0, "igst": 0.0, "grand_total": 0.0},
            }

    gst_applicable = _client_gst_applicable_for_enquiry(db, enquiry_id)
    if bill_additional_in_fx:
        currency_label = add_billing_curr
    else:
        currency_label = "USD" if usd_line_invoice else "INR"

    lines: list = []
    sn = 0
    grand_taxable = 0.0
    grand_igst = 0.0
    grand_total = 0.0

    if it_norm in ("all", "main") and containers:
        for container in sorted(containers, key=lambda c: c.container_sequence or 0):
            for charge in sorted(
                container.charges or [],
                key=lambda ch: (ch.charge_sequence or 0, ch.id or 0),
            ):
                if charge.account_type != "On Your Account":
                    continue
                vendor_rate = invoice_quote_service.client_rate_for_invoice(charge)
                if vendor_rate is None:
                    continue
                line_curr = (charge.currency or "INR").upper()
                if apply_line_currency_split and not invoice_quote_service.belongs_to_currency_invoice(
                    line_curr, invoice_currency_bucket
                ):
                    continue
                sac_code = resolve_hsn_sac(
                    charge.charge_description,
                    getattr(charge, "hsn_sac", None),
                )
                gst_pct = igst_percent_for_charge(
                    charge.charge_description, gst_applicable=gst_applicable
                )
                try:
                    if usd_line_invoice:
                        curr_amt, roe_display, taxable_amt = (
                            invoice_quote_service.taxable_usd_for_invoice_charge(
                                charge, vendor_rate, recorded_usd_roe or 0.0
                            )
                        )
                    else:
                        curr_amt, roe_display, taxable_amt = (
                            invoice_quote_service.taxable_inr_for_invoice_charge(
                                charge, vendor_rate
                            )
                        )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                igst_amt = taxable_amt * (gst_pct / 100.0) if gst_applicable else 0.0
                line_total = taxable_amt + igst_amt
                sn += 1
                qty = float(charge.quantity or 0)
                grand_taxable += taxable_amt
                grand_igst += igst_amt
                grand_total += line_total
                preview_rate, preview_curr = _zoho_preview_rate_currency(
                    usd_line_invoice=usd_line_invoice,
                    unit_rate_foreign=vendor_rate,
                    taxable_amt=taxable_amt,
                    quantity=qty,
                    currency_label=currency_label,
                )
                lines.append(
                    {
                        "index": sn,
                        "item_description": _zoho_display_description(charge.charge_description),
                        "charge_description": charge.charge_description,
                        "hsn_sac": sac_code,
                        "quantity": qty,
                        "qty_label": f"{qty:g} unit" if qty != 1 else "1",
                        "rate": preview_rate,
                        "currency": preview_curr,
                        "taxable_amount": round(taxable_amt, 2),
                        "igst_percent": gst_pct if gst_applicable else 0,
                        "igst_amount": round(igst_amt, 2),
                        "amount": round(line_total, 2),
                        **_invoice_line_calc_fields(
                            usd_line_invoice=usd_line_invoice,
                            line_currency=line_curr,
                            fx_amount=curr_amt,
                            roe=roe_display,
                            taxable_amt=taxable_amt,
                        ),
                    }
                )

    if it_norm in ("all", "additional"):
        for add_doc in additional_docs:
            for charge in iter_additional_invoice_charges(add_doc.metadata_info):
                desc_val = charge.get("charge_details") or "Additional Charge"
                sac_code = charge.get("hsn_sac") or resolve_hsn_sac(desc_val, None)
                gst_pct = igst_percent_for_charge(desc_val, gst_applicable=gst_applicable)
                try:
                    curr_amt = float(charge.get("amount", 0) or 0)
                except (ValueError, TypeError):
                    curr_amt = 0.0
                curr = (charge.get("currency") or "INR").upper()
                if apply_line_currency_split and not invoice_quote_service.belongs_to_currency_invoice(
                    curr, invoice_currency_bucket
                ):
                    continue
                meta_roe = charge.get("roe")
                try:
                    if usd_line_invoice:
                        note_roe = recorded_usd_roe
                        if bill_additional_in_fx:
                            try:
                                _, note_roe, _ = (
                                    invoice_quote_service.taxable_inr_for_additional_amount(
                                        curr_amt,
                                        curr,
                                        containers or [],
                                        exchange_rate=meta_roe,
                                    )
                                )
                            except ValueError:
                                note_roe = meta_roe or recorded_usd_roe
                        curr_amt, roe_display, taxable_amt = (
                            invoice_quote_service.taxable_usd_for_additional_amount(
                                curr_amt, note_roe or 0.0
                            )
                        )
                    else:
                        curr_amt, roe_display, taxable_amt = (
                            invoice_quote_service.taxable_inr_for_additional_amount(
                                curr_amt, curr, containers or [], exchange_rate=meta_roe
                            )
                        )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc
                igst_amt = taxable_amt * (gst_pct / 100.0) if gst_applicable else 0.0
                line_total = taxable_amt + igst_amt
                sn += 1
                grand_taxable += taxable_amt
                grand_igst += igst_amt
                grand_total += line_total
                add_qty = 1.0
                preview_rate, preview_curr = _zoho_preview_rate_currency(
                    usd_line_invoice=usd_line_invoice,
                    unit_rate_foreign=curr_amt,
                    taxable_amt=taxable_amt,
                    quantity=add_qty,
                    currency_label=currency_label,
                )
                lines.append(
                    {
                        "index": sn,
                        "item_description": _zoho_display_description(desc_val),
                        "charge_description": desc_val,
                        "hsn_sac": sac_code,
                        "quantity": add_qty,
                        "qty_label": "1 unit",
                        "rate": preview_rate,
                        "currency": preview_curr,
                        "taxable_amount": round(taxable_amt, 2),
                        "igst_percent": gst_pct if gst_applicable else 0,
                        "igst_amount": round(igst_amt, 2),
                        "amount": round(line_total, 2),
                        **_invoice_line_calc_fields(
                            usd_line_invoice=usd_line_invoice,
                            line_currency=curr,
                            fx_amount=curr_amt,
                            roe=roe_display,
                            taxable_amt=taxable_amt,
                        ),
                    }
                )

    if apply_line_currency_split and not lines and not (it_norm == "additional" and not additional_doc_id):
        bucket_label = (invoice_currency_bucket or "inr").upper()
        raise HTTPException(
            status_code=422,
            detail=f"No billable {bucket_label} charge lines on this job for this invoice.",
        )

    return {
        "source": source,
        "roe_required": False,
        "currency_label": currency_label,
        "gst_applicable": gst_applicable,
        "lines": lines,
        "totals": {
            "taxable": round(grand_taxable, 2),
            "igst": round(grand_igst, 2),
            "grand_total": round(grand_total, 2),
        },
    }


@router.get("/rates-preview/{enquiry_id}")
def get_invoice_rates_preview(
    enquiry_id: int,
    currency_mode: Optional[str] = Query(None),
    item_type: str = Query("all"),
    additional_doc_id: Optional[int] = Query(None),
    usd_roe: Optional[float] = Query(None),
    db: Session = Depends(get_db),
):
    """Charge lines + Zoho booking preview (final quote preferred)."""
    return build_zoho_booking_preview(
        db,
        enquiry_id,
        item_type=item_type,
        currency_mode=currency_mode,
        additional_doc_id=additional_doc_id,
        usd_roe=usd_roe,
    )

@router.get("/tracker")
def invoice_tracker_dashboard(
    due_soon_days: int = Query(5, ge=0, le=30),
    client_name: Optional[str] = Query(None),
    months_back: int = Query(12, ge=1, le=36),
    db: Session = Depends(get_db),
):
    """Past-due and due-soon invoices plus collection analytics."""
    from backend.services.invoice_tracker_service import get_invoice_tracker_dashboard

    try:
        return get_invoice_tracker_dashboard(
            db,
            due_soon_days=due_soon_days,
            client_name=client_name,
            months_back=months_back,
        )
    except Exception as exc:
        logger.exception("Invoice tracker dashboard failed")
        db.rollback()
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/list")
def list_all_invoices(db: Session = Depends(get_db)):
    """List all recorded invoices for payment tracking"""
    invoices = db.query(
            Invoice,
            Enquiry.enquiry_number,
            Enquiry.client_name,
            Enquiry.origin,
            Enquiry.destination,
        )\
        .join(Enquiry, Invoice.enquiry_id == Enquiry.id)\
        .order_by(Invoice.created_at.desc()).all()
    
    result = []
    for inv, enq_num, client, origin, destination in invoices:
        inv_dict = {
            "id": inv.id,
            "enquiry_id": inv.enquiry_id,
            "invoice_number": resolve_display_invoice_number(
                invoice_number=inv.invoice_number,
                zoho_invoice_number=inv.zoho_invoice_number,
                zoho_books_invoice_id=inv.zoho_books_invoice_id,
            ),
            "invoice_number_pending_zoho": is_atlas_pending_invoice_number(inv.invoice_number),
            "invoice_date": inv.invoice_date,
            "payment_due_date": inv.payment_due_date,
            "place_of_supply": inv.place_of_supply,
            "enquiry_number": enq_num,
            "client_name": client,
            "origin": origin or "",
            "destination": destination or "",
            "is_paid": is_payment_received(inv),
            "payment_date": inv.payment_date,
            "payment_type": inv.payment_type,
            "payment_reference": inv.payment_reference,
            "received_amount": inv.received_amount,
            "status": inv.status,
            "irn": inv.irn,
            "customer_invoice_no": inv.customer_invoice_no,
            "item_type": getattr(inv, "item_type", "all"),
            "remark": getattr(inv, "remark", None),
            "additional_doc_id": getattr(inv, "additional_doc_id", None),
            "currency_mode": getattr(inv, "currency_mode", None),
            "usd_roe": getattr(inv, "usd_roe", None),
        }
        result.append(inv_dict)
    return result

@router.put("/payment/{invoice_id}")
def record_invoice_payment(invoice_id: int, payment: InvoicePayment, db: Session = Depends(get_db)):
    """Record payment for a specific invoice"""
    db_invoice = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not db_invoice:
        raise HTTPException(status_code=404, detail="Invoice not found")

    if db_invoice.payment_date:
        # Finance may correct a saved receipt; keep the old values in the log.
        logger.warning(
            "Invoice %s payment changed: date %s -> %s, amount %s -> %s, reference %s -> %s",
            db_invoice.invoice_number,
            db_invoice.payment_date,
            payment.payment_date,
            db_invoice.received_amount,
            payment.received_amount,
            db_invoice.payment_reference,
            payment.payment_reference,
        )

    db_invoice.is_paid = True
    db_invoice.payment_date = payment.payment_date
    db_invoice.payment_type = payment.payment_type or "NEFT"
    if payment.payment_reference:
        db_invoice.payment_reference = payment.payment_reference
    if payment.received_amount is not None:
        db_invoice.received_amount = payment.received_amount

    # Also update shipment status if exists (UTR optional)
    status = db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == db_invoice.enquiry_id).first()
    if status:
        status.pay_client = datetime.datetime.combine(payment.payment_date, datetime.time.min)
        if payment.payment_reference:
            status.utr_number = payment.payment_reference
        if payment.received_amount is not None:
            status.payment_amount = int(payment.received_amount)
    
    db.commit()
    logger.info(f"Payment recorded for invoice {db_invoice.invoice_number}")
    return {"message": "Payment recorded successfully"}


@router.get("/generate/{enquiry_id}")
def generate_invoice_pdf(
    enquiry_id: int, 
    invoice_number: str,
    invoice_date: str,
    invoice_type: str = "draft",  # 'draft', 'tax', or 'proforma'
    place_of_supply: str = "06AAFCL3674H1ZE/Gurugram",
    irn: str = None,
    customer_invoice_no: Optional[str] = None,
    item_type: str = "all",      # 'all', 'main', or 'additional'
    currency_mode: Optional[str] = None,
    additional_doc_id: Optional[int] = None,
    usd_roe: Optional[float] = Query(
        None,
        description="Manual USD→INR ROE for USD dual invoices (required; never uses live API)",
    ),
    consignee: Optional[str] = None,
    vessel: Optional[str] = None,
    voyage: Optional[str] = None,
    port_of_origin: Optional[str] = None,
    final_destination: Optional[str] = None,
    etd: Optional[str] = None,
    eta: Optional[str] = None,
    master_number: Optional[str] = None,
    db: Session = Depends(get_db)
):
    # 1. Fetch Data
    logger.info(f"Generating invoice PDF for enquiry ID {enquiry_id}")
    enquiry = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if not enquiry:
        logger.warning(f"Failed to generate invoice PDF: Enquiry {enquiry_id} not found")
        raise HTTPException(status_code=404, detail="Enquiry not found")

    is_proforma = (invoice_type or "").strip().lower() == "proforma"
    if not is_proforma:
        _reject_main_invoice_when_booking_cancelled(db, enquiry_id, item_type)

    # Fetch charge containers — post-SI final quote when present, else accepted quote
    containers, charge_source = invoice_quote_service.get_invoice_charge_containers(db, enquiry_id)
    if not charge_source:
        raise HTTPException(status_code=404, detail="No accepted quote found for this enquiry")

    logger.info(
        "Invoice PDF enquiry_id=%s using charge_source=%s line_containers=%s",
        enquiry_id,
        charge_source,
        len(containers),
    )

    # Fetch Shipment Status for Invoice Details (Invoice No, Date, etc.)
    status = db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()

    invoice_currency_bucket = (currency_mode or "inr").strip().lower()
    if invoice_currency_bucket not in ("usd", "inr"):
        invoice_currency_bucket = "inr"
    invoicing_type = client_invoicing_service.get_customer_invoicing_type_for_enquiry(
        db, enquiry_id
    )
    dual_currency_split = client_invoicing_service.is_dual_usd_inr_invoicing(invoicing_type)
    apply_line_currency_split = dual_currency_split and item_type in ("all", "main")
    if not apply_line_currency_split:
        invoice_currency_bucket = None
    # USD dual invoices use the same GST columns as INR; settle in USD (no ROE multiply).
    usd_line_invoice = invoice_currency_bucket == "usd"
    it_norm = (item_type or "all").strip().lower()
    additional_docs = _load_additional_invoice_docs(
        db, enquiry_id, item_type=it_norm, additional_doc_id=additional_doc_id
    )
    add_billing_curr = (
        _additional_docs_billing_currency(additional_docs)
        if it_norm == "additional"
        else None
    )
    bill_additional_in_fx = bool(
        it_norm == "additional" and add_billing_curr and add_billing_curr != "INR"
    )
    if bill_additional_in_fx:
        usd_line_invoice = add_billing_curr == "USD"
    amount_total_header = (
        f"Amt in {add_billing_curr}"
        if bill_additional_in_fx
        else ("Amt in USD" if usd_line_invoice else "Amt in INR")
    )

    # Prefer the matching saved invoice (same item/currency) for IRN + recorded ROE.
    saved_inv_q = db.query(Invoice).filter(Invoice.enquiry_id == enquiry_id)
    if it_norm == "additional":
        saved_inv_q = saved_inv_q.filter(Invoice.item_type == "additional")
        if additional_doc_id is not None:
            saved_inv_q = saved_inv_q.filter(Invoice.additional_doc_id == additional_doc_id)
    else:
        saved_inv_q = saved_inv_q.filter(Invoice.item_type.in_(["all", "main"]))
        if invoice_currency_bucket in ("usd", "inr"):
            saved_inv_q = saved_inv_q.filter(Invoice.currency_mode == invoice_currency_bucket)
    saved_inv = saved_inv_q.order_by(Invoice.id.desc()).first()

    if not irn and saved_inv and saved_inv.irn:
        irn = saved_inv.irn

    # Resolve invoice calendar date early — used for display / due date.
    inv_date_for_roe = datetime.date.today()
    if invoice_date:
        for _fmt in ("%Y-%m-%d", "%d-%b-%y", "%d-%b-%Y"):
            try:
                inv_date_for_roe = datetime.datetime.strptime(invoice_date.strip(), _fmt).date()
                break
            except ValueError:
                continue

    # USD ROE: query param (what user entered) → saved invoice ROE. Never live API.
    recorded_usd_roe: Optional[float] = None
    if usd_line_invoice and not bill_additional_in_fx:
        manual_roe: Optional[float] = None
        if usd_roe is not None:
            try:
                manual_val = float(usd_roe)
            except (TypeError, ValueError):
                manual_val = 0.0
            if manual_val > 0:
                manual_roe = round(manual_val, 2)
            else:
                raise HTTPException(
                    status_code=422,
                    detail="usd_roe must be greater than 0 when provided",
                )
        if manual_roe is None and saved_inv and saved_inv.usd_roe is not None:
            try:
                saved_val = float(saved_inv.usd_roe)
            except (TypeError, ValueError):
                saved_val = 0.0
            if saved_val > 0:
                manual_roe = round(saved_val, 2)
        if manual_roe is None:
            raise HTTPException(
                status_code=422,
                detail=(
                    "USD ROE is required for this invoice. Enter the rate used when the "
                    "draft was created (live API rate is not used)."
                ),
            )
        recorded_usd_roe = manual_roe
        logger.info(
            "USD invoice enquiry_id=%s using recorded/manual ROE=%s",
            enquiry_id,
            recorded_usd_roe,
        )

    # 3. PDF Setup
    buffer = io.BytesIO()
    doc = SimpleDocTemplate(buffer, pagesize=A4, rightMargin=15, leftMargin=15, topMargin=20, bottomMargin=20)
    elements = []
    styles = getSampleStyleSheet()
    
    # Custom Styles
    header_style = ParagraphStyle(
        'HeaderStyle',
        parent=styles['Normal'],
        fontSize=10,
        leading=12,
        alignment=0, # Left
        textColor=colors.black
    )
    
    title_style = ParagraphStyle(
        'TitleStyle',
        parent=styles['Heading1'],
        fontSize=14,
        alignment=1, # Center
        spaceAfter=10
    )

    # 3. Header
    # Left Column: Logo
    logo_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "logipod_logo.jpg")
    header_logo_elements = []
    if os.path.exists(logo_path):
        img = Image(logo_path)
        img.drawHeight = 0.8*inch 
        img.drawWidth = 1.6*inch # Aspect ratio
        img.hAlign = 'LEFT'
        header_logo_elements.append(img)

    # Right Column: Company Details
    header_text_elements = []
    header_text_elements.append(Paragraph("<b>LOGIPOD LOGISTICS PRIVATE LIMITED</b>", 
                              ParagraphStyle('HeaderBold', parent=header_style, fontSize=12, spaceAfter=2)))
    header_text_elements.append(Paragraph("<b>HEAD-OFFICE ADDRESS:</b>", 
                              ParagraphStyle('HeaderBold', parent=header_style, fontSize=8, spaceAfter=1)))
    header_text_elements.append(Paragraph("LOGIPOD LOGISTICS PRIVATE LIMITED, ENKAY SQUARE, 3rd FLOOR, 448A,UDYOG VIHAR PHASE 5,GURUGRAM, HARYANA, PIN:122016", 
                              ParagraphStyle('HeaderNormal', parent=header_style, fontSize=8, leading=10)))
    header_text_elements.append(Paragraph("[Contact Phone: +91 9988553772] GSTIN: 06AAFCL3674H1ZE", 
                              ParagraphStyle('HeaderNormal', parent=header_style, fontSize=8, leading=10)))
    
    # Header Table
    header_data = [[header_logo_elements, header_text_elements]]
    t_header = Table(header_data, colWidths=[2.0*inch, 5.5*inch])
    t_header.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('ALIGN', (0,0), (-1,-1), 'LEFT'),
        ('LEFTPADDING', (0,0), (-1,-1), 0),
        ('RIGHTPADDING', (0,0), (-1,-1), 0),
    ]))
    elements.append(t_header)

    elements.append(Spacer(1, 10))
    
    # ... Imports ...
    from backend.models.client_origin import ClientOrigin
    from backend.utils.client_utils import strip_branch_suffix
    from backend.services.client_invoicing_service import get_client_master_for_enquiry

    base_client_name = strip_branch_suffix(enquiry.client_name)
    client_master = get_client_master_for_enquiry(db, enquiry_id)
    client_origin = None
    if client_master and client_master.origin_id:
        client_origin = db.query(ClientOrigin).filter(ClientOrigin.id == client_master.origin_id).first()
    if not client_origin:
        client_origin = db.query(ClientOrigin).filter(ClientOrigin.unique_client_name == base_client_name).first()
    
    # Company name from origin; address/GST from the billed location (master)
    cust_name = client_origin.unique_client_name if client_origin else (
        strip_branch_suffix(client_master.client_name) if client_master else base_client_name
    )
    if client_master and (client_master.office_address or client_master.office_location):
        cust_addr = client_master.office_address or client_master.office_location
    elif client_origin:
        cust_addr = client_origin.office_address or "Address specific to client..."
    else:
        cust_addr = "Address specific to client..."
    _inv_gstin = client_invoicing_service.get_customer_gstin_for_enquiry(db, enquiry_id)
    cust_gst = _inv_gstin if _inv_gstin else "N/A"
    cust_code = client_master.client_code if client_master else "N/A"
    # Default True for legacy clients; False = SEZ under LUT (no IGST)
    gst_applicable = True if client_master is None else (client_master.gst_applicable is not False)

    cust_invoice_no = (customer_invoice_no or "").strip()
    if not cust_invoice_no and status and getattr(status, "si_number", None):
        cust_invoice_no = (status.si_number or "").strip()
    if not cust_invoice_no:
        saved_inv = db.query(Invoice).filter(Invoice.enquiry_id == enquiry_id).first()
        if saved_inv and getattr(saved_inv, "customer_invoice_no", None):
            cust_invoice_no = (saved_inv.customer_invoice_no or "").strip()
    if not cust_invoice_no:
        cust_invoice_no = "N/A"
    
    shipper_val = "N/A"
    if client_master:
        shipper_val = f"{client_master.client_name}<br/>{client_master.office_address}"
    elif client_origin:
        shipper_val = f"{client_origin.unique_client_name}<br/>{client_origin.office_address}"
        
    def _pdf_text(*candidates):
        for raw in candidates:
            text = (str(raw).strip() if raw is not None else "")
            if text and text.upper() not in ("N/A", "---", "-"):
                return text
        return "N/A"

    consignee_val = _pdf_text(consignee, status.consignee if status else None)
    por = _pdf_text(port_of_origin, status.port_of_origin if status else None)
    pod = _pdf_text(final_destination, status.final_destination if status else None)
    vessel = _pdf_text(vessel, status.vessel if status else None)
    voyage = _pdf_text(voyage, status.voyage if status else None)

    def _pdf_date(override, dt_val):
        text = _pdf_text(override)
        if text != "N/A":
            for fmt in ("%Y-%m-%d", "%d-%b-%y", "%d-%b-%Y", "%d/%m/%Y"):
                try:
                    return datetime.datetime.strptime(text, fmt).strftime("%d-%b-%y")
                except ValueError:
                    continue
            return text
        if dt_val:
            return dt_val.strftime("%d-%b-%y")
        return "N/A"

    etd = _pdf_date(etd, status.etd if status else None)
    eta = _pdf_date(eta, status.eta if status else None)
    master_no = _pdf_text(master_number, status.master_number if status else None)
    reverse_charge = "No"
    
    job_no = enquiry.enquiry_number or "N/A"
    job_date = enquiry.created_at.strftime("%d-%b-%y")
    # When HBL is required, House Number on invoice = Job Number (sale/enquiry no.)
    if getattr(enquiry, "hbl_required", False) and job_no != "N/A":
        house_no = job_no
    else:
        house_no = "N/A"
    
    if is_proforma:
        inv_no_val = (invoice_number or "").strip() or "PROFORMA"
    else:
        inv_no_val = invoice_number if invoice_number else "INV-DRAFT"
    inv_date_val = inv_date_for_roe.strftime("%d-%b-%y")
        
    due_date_val = "N/A"
    if client_master and client_master.credit_period:
        try:
             due = inv_date_for_roe + datetime.timedelta(days=client_master.credit_period)
             due_date_val = due.strftime("%d-%b-%y")
        except Exception:
             pass
    
    # --- Layout Construction ---
    
    # DRAFT / TAX / PROFORMA header
    type_key = (invoice_type or "draft").strip().lower()
    is_tax = type_key == "tax"
    if type_key == "proforma":
        title_text = "<b>PROFORMA INVOICE</b>"
        title_color = colors.HexColor('#1a3a5c')
    elif is_tax:
        title_text = "<b>TAX INVOICE</b>"
        title_color = colors.HexColor('#1a3a5c')
    else:
        title_text = "<b>DRAFT - INVOICE</b>"
        title_color = colors.black
    title_box = Table([[Paragraph(title_text, ParagraphStyle('TitleBox', parent=styles['Heading3'], alignment=1, fontSize=11, textColor=title_color))]], colWidths=[7.5*inch])
    title_box.setStyle(TableStyle([
        ('BOX', (0,0), (-1,-1), 1, colors.black),
        ('TOPPADDING', (0,0), (-1,-1), 2),
        ('BOTTOMPADDING', (0,0), (-1,-1), 2),
        ('ALIGN', (0,0), (-1,-1), 'CENTER'),
    ]))
    elements.append(title_box)
    if not gst_applicable:
        sez_lut_style = ParagraphStyle(
            'SezLutNote',
            parent=styles['Normal'],
            fontSize=7,
            leading=9,
            alignment=1,
            textColor=colors.HexColor('#1a3a5c'),
            spaceBefore=3,
            spaceAfter=2,
        )
        elements.append(Paragraph(
            "Supply meant for authorised operations of SEZ under LUT without payment of IGST, "
            "in accordance with Section 16 of the IGST Act, 2017.",
            sez_lut_style,
        ))
    elements.append(Spacer(1, 5))
    
    # Styles for details
    label_style = ParagraphStyle('LabelStyle', parent=styles['Normal'], fontSize=7, leading=8, fontName='Helvetica-Bold')
    value_style = ParagraphStyle('ValueStyle', parent=styles['Normal'], fontSize=7, leading=8, fontName='Helvetica')
    # firstLineIndent keeps wrap lines aligned with the first character of the value text
    value_wrap_style = ParagraphStyle('ValueWrap', parent=styles['Normal'], fontSize=7, leading=8,
                                      fontName='Helvetica', leftIndent=0)

    def kv_row(label, value):
        """Label column gets the colon; value column is plain text so word-wrap aligns cleanly."""
        return [Paragraph(f"{label} :", label_style), Paragraph(pdf_paragraph_markup(value), value_wrap_style)]

    # Left Column Data
    left_col_data = []
    left_col_data.append(kv_row("Customer", f"{cust_name}<br/>{cust_addr}<br/>GST ID: {cust_gst}"))
    left_col_data.append([Spacer(1, 2), Spacer(1, 2)])
    left_col_data.append(kv_row("Shipper", shipper_val))
    left_col_data.append([Spacer(1, 2), Spacer(1, 2)])
    left_col_data.append(kv_row("Consignee", consignee_val))
    left_col_data.append([Spacer(1, 2), Spacer(1, 2)])
    left_col_data.append(kv_row("Port of Origin", por))
    left_col_data.append(kv_row("Final Destination", pod))
    left_col_data.append(kv_row("Vessel", vessel))
    left_col_data.append(kv_row("Voyage Number", voyage))
    container_no = (status.container_number or "").strip() if status else ""
    if container_no:
        left_col_data.append(kv_row("Container No.", container_no))
    
    # Right Column Data
    right_col_data = []
    right_col_data.append(kv_row("Customer Code", cust_code))
    right_col_data.append(kv_row("Customer Invoice No.", cust_invoice_no))
    right_col_data.append([Spacer(1, 2), Spacer(1, 2)])
    right_col_data.append(kv_row("Invoice Number", inv_no_val))
    # IRN: 64-char hash — same font size as other fields, wraps naturally in the column
    irn_display = irn if irn else ""
    right_col_data.append(kv_row("IRN", irn_display))
    right_col_data.append([Spacer(1, 2), Spacer(1, 2)])
    right_col_data.append(kv_row("Date", inv_date_val))
    right_col_data.append(kv_row("Payment Due Date", due_date_val))
    right_col_data.append(kv_row("Job Number", job_no))
    right_col_data.append(kv_row("Job Date", job_date))
    right_col_data.append(kv_row("Master Number", master_no))
    right_col_data.append(kv_row("House Number", house_no))
    right_col_data.append(kv_row("Reverse Charge", reverse_charge))
    right_col_data.append(kv_row("Place of Supply", place_of_supply if place_of_supply else "GUJARAT"))
    
    left_table = Table(left_col_data, colWidths=[1.35*inch, 2.65*inch])
    left_table.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP')]))

    right_table = Table(right_col_data, colWidths=[1.35*inch, 1.85*inch])
    right_table.setStyle(TableStyle([('VALIGN', (0,0), (-1,-1), 'TOP')]))
    
    main_details_table = Table([[left_table, right_table]], colWidths=[4.0*inch, 3.5*inch])
    main_details_table.setStyle(TableStyle([
        ('VALIGN', (0,0), (-1,-1), 'TOP'),
        ('LEFTPADDING', (0,0), (-1,-1), 0),
        ('RIGHTPADDING', (0,0), (-1,-1), 0),
    ]))
    elements.append(main_details_table)
    elements.append(Spacer(1, 10))
    
    # Charge Details Table (same layout for INR and USD dual invoices)
    # When GST is not applicable (SEZ under LUT), omit Taxable Amt / Rate / IGST.
    if gst_applicable:
        col_widths = [
            0.4*inch, 1.3*inch, 0.6*inch, 0.4*inch, 0.7*inch, 0.4*inch, 0.7*inch,
            0.45*inch, 0.75*inch, 0.4*inch, 0.65*inch, 0.85*inch,
        ]
        headers = [
            "SNo.", "Charge Details", "HSN/SAC", "Curr.", "Rate / Unit", "Unit", "Curr. Amt",
            "ROE", "Taxable Amt", "Rate", "IGST", amount_total_header,
        ]
    else:
        col_widths = [
            0.45*inch, 1.7*inch, 0.75*inch, 0.5*inch, 0.9*inch, 0.5*inch, 0.9*inch,
            0.55*inch, 1.25*inch,
        ]
        headers = [
            "SNo.", "Charge Details", "HSN/SAC", "Curr.", "Rate / Unit", "Unit", "Curr. Amt",
            "ROE", amount_total_header,
        ]

    table_data = [headers]
    grand_total_taxable = 0.0
    grand_total_igst = 0.0
    grand_total_inr = 0.0
    grand_total_curr_amt = 0.0
    sn = 1
    
    # Styles for table
    t_style_header = ParagraphStyle('THeader', parent=styles['Normal'], fontSize=6, fontName='Helvetica-Bold', alignment=1)
    t_style_row = ParagraphStyle('TRow', parent=styles['Normal'], fontSize=6, fontName='Helvetica', alignment=1)
    t_style_row_left = ParagraphStyle('TRowLeft', parent=styles['Normal'], fontSize=6, fontName='Helvetica', alignment=0)
    
    # Re-map headers to Paragraphs
    table_data[0] = [Paragraph(h, t_style_header) for h in headers]

    if item_type in ["all", "main"]:
        for container in sorted(containers, key=lambda c: c.container_sequence or 0):
            for charge in sorted(
                container.charges or [],
                key=lambda ch: (ch.charge_sequence or 0, ch.id or 0),
            ):
                if charge.account_type != "On Your Account":
                    continue

                vendor_rate_per_unit = _client_rate_for_invoice(charge)
                if vendor_rate_per_unit is None:
                    continue

                line_curr = (charge.currency or "INR").upper()
                if apply_line_currency_split and not invoice_quote_service.belongs_to_currency_invoice(
                    line_curr, invoice_currency_bucket
                ):
                    continue

                sac_code = resolve_hsn_sac(
                    charge.charge_description,
                    getattr(charge, "hsn_sac", None),
                )
                gst_pct = igst_percent_for_charge(
                    charge.charge_description, gst_applicable=gst_applicable
                )

                qty = charge.quantity
                unit_val = f"{qty:.2f}"

                try:
                    if usd_line_invoice:
                        curr_amt, roe_display, taxable_amt = (
                            invoice_quote_service.taxable_usd_for_invoice_charge(
                                charge, vendor_rate_per_unit, recorded_usd_roe or 0.0
                            )
                        )
                    else:
                        curr_amt, roe_display, taxable_amt = (
                            invoice_quote_service.taxable_inr_for_invoice_charge(
                                charge, vendor_rate_per_unit
                            )
                        )
                except ValueError as exc:
                    raise HTTPException(status_code=422, detail=str(exc)) from exc

                rate_val = f"{vendor_rate_per_unit:.2f}"
                igst_amt = taxable_amt * (gst_pct / 100.0)
                line_total = taxable_amt + igst_amt
                grand_total_taxable += taxable_amt
                grand_total_igst += igst_amt
                grand_total_inr += line_total
                grand_total_curr_amt += curr_amt

                row = [
                    Paragraph(str(sn), t_style_row),
                    Paragraph(pdf_paragraph_markup(charge.charge_description), t_style_row_left),
                    Paragraph(sac_code, t_style_row),
                    Paragraph(line_curr, t_style_row),
                    Paragraph(rate_val, t_style_row),
                    Paragraph(unit_val, t_style_row),
                    Paragraph(f"{curr_amt:.2f}", t_style_row),
                    Paragraph(f"{roe_display:.2f}", t_style_row),
                ]
                if gst_applicable:
                    row.extend([
                        Paragraph(f"{taxable_amt:.2f}", t_style_row),
                        Paragraph(f"{gst_pct:.0f}%", t_style_row),
                        Paragraph(f"{igst_amt:.2f}", t_style_row),
                    ])
                row.append(Paragraph(f"{line_total:.2f}", t_style_row))
                table_data.append(row)
                sn += 1
            
    # --- Add Additional Shipping Line Invoices (from tracking info metadata) ---
    if item_type in ["all", "additional"]:
        for add_doc in additional_docs:
          for charge in iter_additional_invoice_charges(add_doc.metadata_info):
            desc_val = charge.get("charge_details") or "Additional Charge"

            # Determine SAC and GST
            sac_code = charge.get("hsn_sac") or "996511"
            gst_pct = igst_percent_for_charge(desc_val, gst_applicable=gst_applicable)

            try:
                curr_amt = float(charge.get("amount", 0) or 0)
            except (ValueError, TypeError):
                curr_amt = 0.0

            curr = (charge.get("currency") or "INR").upper()
            if apply_line_currency_split and not invoice_quote_service.belongs_to_currency_invoice(
                curr, invoice_currency_bucket
            ):
                continue
            meta_roe = charge.get("roe")
            try:
                if usd_line_invoice:
                    note_roe = recorded_usd_roe
                    if bill_additional_in_fx:
                        try:
                            _, note_roe, _ = (
                                invoice_quote_service.taxable_inr_for_additional_amount(
                                    curr_amt, curr, containers, exchange_rate=meta_roe
                                )
                            )
                        except ValueError:
                            note_roe = meta_roe or recorded_usd_roe
                    curr_amt, roe_display, taxable_amt = (
                        invoice_quote_service.taxable_usd_for_additional_amount(
                            curr_amt, note_roe or 0.0
                        )
                    )
                else:
                    curr_amt, roe_display, taxable_amt = (
                        invoice_quote_service.taxable_inr_for_additional_amount(
                            curr_amt, curr, containers, exchange_rate=meta_roe
                        )
                    )
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

            igst_amt = taxable_amt * (gst_pct / 100.0)
            line_total = taxable_amt + igst_amt
            grand_total_taxable += taxable_amt
            grand_total_igst += igst_amt
            grand_total_inr += line_total
            grand_total_curr_amt += curr_amt

            add_row = [
                Paragraph(str(sn), t_style_row),
                Paragraph(pdf_paragraph_markup(desc_val), t_style_row_left),
                Paragraph(sac_code, t_style_row),
                Paragraph(curr, t_style_row),
                Paragraph(f"{curr_amt:.2f}", t_style_row),
                Paragraph("1.00", t_style_row),
                Paragraph(f"{curr_amt:.2f}", t_style_row),
                Paragraph(f"{roe_display:.2f}", t_style_row),
            ]
            if gst_applicable:
                add_row.extend([
                    Paragraph(f"{taxable_amt:.2f}", t_style_row),
                    Paragraph(f"{gst_pct:.0f}%", t_style_row),
                    Paragraph(f"{igst_amt:.2f}", t_style_row),
                ])
            add_row.append(Paragraph(f"{line_total:.2f}", t_style_row))
            table_data.append(add_row)
            sn += 1

    if apply_line_currency_split and sn == 1:
        bucket_label = (invoice_currency_bucket or "inr").upper()
        raise HTTPException(
            status_code=422,
            detail=f"No billable {bucket_label} charge lines on this job for this invoice.",
        )

    # Single summary row: taxable + IGST + total under their columns (INR and USD)
    total_val = Paragraph(f"<b>{grand_total_inr:.2f}</b>", t_style_row)
    if gst_applicable:
        taxable_total_val = Paragraph(f"<b>{grand_total_taxable:.2f}</b>", t_style_row)
        igst_total_val = Paragraph(f"<b>{grand_total_igst:.2f}</b>", t_style_row)
        table_data.append([
            '',
            Paragraph('<b>Total</b>', t_style_row),
            '', '', '', '', '', '',
            taxable_total_val,
            '',
            igst_total_val,
            total_val,
        ])
    else:
        table_data.append([
            '',
            Paragraph('<b>Total</b>', t_style_row),
            '', '', '', '', '', '',
            total_val,
        ])
    charge_table_style = TableStyle([
        ('GRID', (0, 0), (-1, -1), 0.5, colors.black),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('SPAN', (1, -1), (7, -1)),
        ('ALIGN', (1, -1), (7, -1), 'RIGHT'),
        ('FONTNAME', (0, -1), (-1, -1), 'Helvetica-Bold'),
        ('TOPPADDING', (0, 0), (-1, -1), 2),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 2),
    ])

    t_charges = Table(table_data, colWidths=col_widths, repeatRows=1)
    t_charges.setStyle(charge_table_style)
    
    elements.append(t_charges)
    elements.append(Spacer(1, 10))

    # 7. Terms and Conditions & Bank Details
    
    # Terms
    terms_text = """
    <b>Terms and Conditions:</b><br/>
    1. DD should be made out to <b>LOGIPOD LOGISTICS PRIVATE LIMITED</b>. The company is not responsible for any cash settlement without an official receipt.<br/>
    2. Any discrepancy should be notified to us in writing within 7 days from the invoice date, otherwise it will be presumed that the amount reflected on the bill is correct and have been verified at your end. Payment must be received within the agreed credit period, failing which interest @24% per annum will be charged on overdue invoices. All Objections/Claims are subject to Gurugram Jurisdiction.
    """
    elements.append(Paragraph(terms_text, ParagraphStyle('TermsStyle', parent=styles['Normal'], fontSize=6, leading=8)))
    elements.append(Spacer(1, 5))

    bank_style = ParagraphStyle('BankStyle', parent=styles['Normal'], fontSize=7, leading=9)
    bank_title = Paragraph("<b><u>Bank Details for Payment</u></b>", bank_style)
    bank_inr = Paragraph(pdf_bank_section_html("inr", "INR account details"), bank_style)
    bank_usd = Paragraph(pdf_bank_section_html("usd", "USD account details"), bank_style)
    bank_data = [
        [bank_title, ""],
        [bank_inr, bank_usd],
    ]
    t_bank = Table(bank_data, colWidths=[3.5 * inch, 3.5 * inch])
    t_bank.setStyle(TableStyle([
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ALIGN', (0, 0), (-1, -1), 'LEFT'),
        ('GRID', (0, 0), (-1, -1), 0.5, colors.grey),
        ('SPAN', (0, 0), (1, 0)),
        ('PADDING', (0, 0), (-1, -1), 5),
    ]))
    elements.append(t_bank)
    elements.append(Spacer(1, 10))
    
    # 8. Signature Area
    sig_data = [
        ["", "For LOGIPOD LOGISTICS PRIVATE LIMITED"],
        ["", ""],
        ["", ""],
        ["", "Authorized Signatory"]
    ]
    t_sig = Table(sig_data, colWidths=[4*inch, 3*inch])
    t_sig.setStyle(TableStyle([
        ('ALIGN', (1,0), (1,-1), 'CENTER'),
        ('FONTNAME', (1,0), (1,0), 'Helvetica-Bold'),
        ('FONTSIZE', (1,0), (1,0), 8),
    ]))
    elements.append(t_sig)

    # Build PDF
    doc.build(elements)
    buffer.seek(0)
    
    filename = f"INV_{enquiry.enquiry_number}.pdf"
    logger.info(f"Successfully generated invoice PDF {filename} for enquiry {enquiry_id}")
    return Response(content=buffer.getvalue(), media_type="application/pdf", headers={"Content-Disposition": f"attachment; filename={filename}"})
