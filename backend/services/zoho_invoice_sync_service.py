"""Push TMS client invoices to Zoho Books (Accounts Receivable)."""

from __future__ import annotations

import datetime
import re
import time
from typing import Any, Dict, List, Optional, Tuple

_IRN_HEX_RE = re.compile(r"^[a-f0-9]{64}$", re.IGNORECASE)

from sqlalchemy.orm import Session

from backend.models.enquiry import Enquiry
from backend.models.invoice import Invoice
from backend.models.quote import Quote
from backend.models.shipment_status import ShipmentStatus
from backend.services import zoho_books_client
from backend.services.zoho_token_service import zoho_is_configured, zoho_receivables_enabled
from backend.services.client_invoicing_service import (
    get_client_master_for_enquiry,
    get_customer_gstin_for_enquiry,
)
from backend.utils.client_utils import strip_branch_suffix
from backend.services.invoice_service import (
    apply_zoho_books_invoice_number,
    prepare_invoice_row_for_zoho_booking,
)
from backend.utils.logger import logger


def format_receivable_invoice_notes(
    *,
    origin: Optional[str] = None,
    destination: Optional[str] = None,
    vessel: Optional[str] = None,
    reference_number: Optional[str] = None,
    master_number: Optional[str] = None,
) -> str:
    """Zoho AR invoice notes: Origin to Destination, Vessel, Master Number."""
    segments: list[str] = []
    o = (origin or "").strip()
    d = (destination or "").strip()
    if o and d:
        segments.append(f"{o} to {d}")
    elif o:
        segments.append(o)
    elif d:
        segments.append(d)

    v = (vessel or "").strip()
    if v:
        segments.append(f"Vessel-{v}")

    ref = (reference_number or master_number or "").strip()
    if ref:
        segments.append(f"Master Number-{ref}")

    return ", ".join(segments)[:1000]


def _port_label(value: Optional[str]) -> str:
    text = (value or "").strip()
    if not text:
        return ""
    if "," in text:
        return text.split(",")[0].strip()
    return text


def shipment_reference_number_for_enquiry(db: Session, enquiry_id: int) -> str:
    """Zoho Books invoice ``reference_number`` (LR / master no.) = tracking master_number."""
    status = (
        db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()
    )
    return ((status.master_number if status else None) or "").strip()


def lr_no_for_enquiry(db: Session, enquiry_id: int) -> str:
    """Alias for shipment_reference_number_for_enquiry (Zoho invoice reference_number)."""
    return shipment_reference_number_for_enquiry(db, enquiry_id)


def _receivable_notes_for_enquiry(db: Session, enquiry_id: int) -> str:
    status = (
        db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()
    )
    enq = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    quote = (
        db.query(Quote)
        .filter(Quote.enquiry_id == enquiry_id, Quote.status == "accepted")
        .order_by(Quote.id.desc())
        .first()
    )

    origin = _port_label(
        (status.port_of_origin if status else None)
        or (quote.port_of_loading if quote else None)
        or (enq.preferred_origin_port if enq else None)
        or (enq.origin if enq else None)
    )
    destination = _port_label(
        (status.final_destination if status else None)
        or (quote.port_of_discharge if quote else None)
        or (enq.preferred_destination_port if enq else None)
        or (enq.destination if enq else None)
    )
    vessel = (
        (status.vessel if status else None)
        or (enq.vessel if enq else None)
        or ""
    ).strip()
    ref_no = shipment_reference_number_for_enquiry(db, enquiry_id)

    notes = format_receivable_invoice_notes(
        origin=origin,
        destination=destination,
        vessel=vessel,
        reference_number=ref_no,
    )
    if notes:
        return notes
    job = (enq.enquiry_number if enq else None) or f"Job-{enquiry_id}"
    return f"Atlas TMS · {job}"[:1000]


def _resolve_customer_contact_id(db: Session, enquiry_id: int) -> Tuple[str, str]:
    from backend.models.client_origin import ClientOrigin
    from backend.models.client_master import ClientMaster

    enq = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if not enq:
        raise ValueError("Enquiry not found")

    base = strip_branch_suffix(enq.client_name or "")
    display = base or (enq.client_name or "").strip()

    origin = db.query(ClientOrigin).filter(ClientOrigin.unique_client_name == base).first()
    if origin:
        display = strip_branch_suffix(origin.unique_client_name or display)

    master = None
    if origin:
        master = (
            db.query(ClientMaster)
            .filter(
                ClientMaster.origin_id == origin.id,
                ClientMaster.client_name == enq.client_name,
            )
            .first()
        )
        if not master:
            master = db.query(ClientMaster).filter(ClientMaster.origin_id == origin.id).first()

    zoho_client_code = (getattr(master, "zoho_client_code", None) or "").strip() if master else ""
    if zoho_client_code:
        contact_id = zoho_books_client.search_customer_contact_id_by_client_code(
            zoho_client_code
        )
        if contact_id:
            return contact_id, display
        raise ValueError(
            f"No Zoho customer with contact_number '{zoho_client_code}'. "
            "Set Client Master → Zoho client code to the Zoho Books Contact # (e.g. LP_C0220)."
        )

    zoho_customer_id = getattr(master, "zoho_customer_id", None) if master else None
    if zoho_customer_id:
        return str(zoho_customer_id), display

    gstin = get_customer_gstin_for_enquiry(db, enquiry_id) or ""

    contact_id: Optional[str] = None
    if gstin:
        contact_id = zoho_books_client.search_customer_contact_id_by_gstin(gstin)
    if not contact_id:
        contact_id = zoho_books_client.search_customer_contact_id(display)
    if not contact_id:
        gst_hint = (
            f"GSTIN '{zoho_books_client.normalize_gstin(gstin)}' or "
            if gstin
            else ""
        )
        raise ValueError(
            f"No Zoho customer contact found for {gst_hint}name '{display}'. "
            "Set Zoho client code (contact_number, e.g. LP_C0220) or Zoho contact ID on client master."
        )
    return contact_id, display


def _persist_zoho_customer_id_after_sync(
    db: Session,
    enquiry_id: int,
    zoho_contact_id: str,
) -> None:
    """Store resolved Zoho customer contact on client master for later bookings."""
    master = get_client_master_for_enquiry(db, enquiry_id)
    if not master:
        return
    cid = (zoho_contact_id or "").strip()
    if not cid:
        return
    existing = (getattr(master, "zoho_customer_id", None) or "").strip()
    if existing:
        if existing != cid:
            logger.warning(
                "client_master id=%s zoho_customer_id=%s unchanged; sync used %s",
                master.id,
                existing,
                cid,
            )
        return
    master.zoho_customer_id = cid
    if not (getattr(master, "zoho_client_code", None) or "").strip():
        try:
            cn = zoho_books_client.fetch_contact_number(cid)
            if cn:
                master.zoho_client_code = cn
        except zoho_books_client.ZohoBooksError:
            logger.debug(
                "Could not fetch Zoho contact_number for contact id=%s", cid, exc_info=True
            )
    logger.info(
        "Saved zoho_customer_id=%s on client_master id=%s (enquiry_id=%s)",
        cid,
        master.id,
        enquiry_id,
    )


def _mark_invoice_sync(
    row: Invoice,
    *,
    status: str,
    books_id: Optional[str] = None,
    books_number: Optional[str] = None,
    error: Optional[str] = None,
) -> None:
    row.zoho_sync_status = status
    if books_id is not None:
        row.zoho_books_invoice_id = books_id
    if books_number is not None:
        apply_zoho_books_invoice_number(row, books_number)
    row.zoho_sync_error = (error or "")[:2000] if error else None
    row.zoho_synced_at = datetime.datetime.utcnow() if status == "synced" else row.zoho_synced_at


def _preview_lines_to_zoho_items(preview: dict) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    gst_applicable = preview.get("gst_applicable") is not False
    for line in preview.get("lines") or []:
        qty = float(line.get("quantity") or 1) or 1
        rate = float(line.get("rate") or 0)
        item: Dict[str, Any] = {
            "name": (line.get("item_description") or "Charge")[:200],
            "description": (line.get("charge_description") or "")[:500],
            "rate": round(rate, 2),
            "quantity": qty,
        }
        hsn = (line.get("hsn_sac") or "").strip()
        if hsn:
            item["hsn_or_sac"] = hsn
        if gst_applicable:
            pct = float(line.get("igst_percent") or 0)
            if pct > 0:
                item["tax_percentage"] = pct
        items.append(item)
    return items


def _zoho_notes_for_invoice_row(db: Session, row: Invoice) -> str:
    """Zoho customer notes — same routing text for main and supplementary invoices."""
    return _receivable_notes_for_enquiry(db, row.enquiry_id)


def _load_zoho_invoice_context(db: Session, row: Invoice) -> dict:
    from backend.routers.invoice import build_zoho_booking_preview

    item_type = (row.item_type or "all").strip().lower()
    preview = build_zoho_booking_preview(
        db,
        row.enquiry_id,
        item_type=item_type,
        currency_mode=row.currency_mode,
        additional_doc_id=row.additional_doc_id,
        usd_roe=row.usd_roe,
    )
    if preview.get("roe_required"):
        raise ValueError("USD ROE is required before booking this invoice in Zoho.")
    line_items = _preview_lines_to_zoho_items(preview)
    if not line_items:
        raise ValueError("No billable lines to book in Zoho for this invoice.")
    customer_id, customer_name = _resolve_customer_contact_id(db, row.enquiry_id)
    notes = _zoho_notes_for_invoice_row(db, row)
    ref_no = shipment_reference_number_for_enquiry(db, row.enquiry_id)
    custom_fields = zoho_books_client.build_lr_no_custom_fields(ref_no) if ref_no else []
    currency_code = (preview.get("currency_label") or "INR").upper()
    return {
        "preview": preview,
        "line_items": line_items,
        "customer_id": customer_id,
        "customer_name": customer_name,
        "notes": notes,
        "reference_number": ref_no,
        "lr_no": ref_no,
        "custom_fields": custom_fields,
        "currency_code": currency_code,
    }


def void_tms_invoice_in_zoho(db: Session, invoice_id: int) -> Invoice:
    if not zoho_receivables_enabled():
        raise ValueError("Zoho receivables integration is disabled.")
    row = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not row:
        raise ValueError("Invoice not found")
    if not row.zoho_books_invoice_id:
        raise ValueError("This invoice was not booked in Zoho.")
    st = (row.zoho_sync_status or "").strip().lower()
    if st == "cancelled":
        return row
    if st == "credited":
        raise ValueError("Cannot void — a credit note was already raised in Zoho.")
    if st != "synced":
        raise ValueError("Only invoices booked in Zoho can be cancelled.")

    zoho_books_client.void_invoice(str(row.zoho_books_invoice_id))
    row.zoho_sync_status = "cancelled"
    row.zoho_sync_error = None
    db.commit()
    db.refresh(row)
    logger.info("Zoho invoice voided TMS invoice id=%s zoho_id=%s", row.id, row.zoho_books_invoice_id)
    return row


def create_credit_note_for_tms_invoice(db: Session, invoice_id: int) -> Invoice:
    if not zoho_receivables_enabled():
        raise ValueError("Zoho receivables integration is disabled.")
    row = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not row:
        raise ValueError("Invoice not found")
    if not row.zoho_books_invoice_id:
        raise ValueError("Book the invoice in Zoho before raising a credit note.")
    st = (row.zoho_sync_status or "").strip().lower()
    if st == "cancelled":
        raise ValueError("Invoice was cancelled in Zoho — credit note is not applicable.")
    if st == "credited" and row.zoho_credit_note_id:
        return row
    if st != "synced":
        raise ValueError("Credit note can only be raised against a synced Zoho invoice.")

    ctx = _load_zoho_invoice_context(db, row)
    cn_date = row.invoice_date.isoformat() if row.invoice_date else datetime.date.today().isoformat()
    ref = f"CN-{row.invoice_number or row.id}"[:100]
    cn_notes = f"Credit note against {row.invoice_number or row.id}. {ctx['notes']}"[:1000]

    resp = zoho_books_client.create_credit_note(
        customer_id=ctx["customer_id"],
        credit_note_date=cn_date,
        line_items=ctx["line_items"],
        invoice_id=str(row.zoho_books_invoice_id),
        reference_number=ref,
        notes=cn_notes,
        custom_fields=ctx["custom_fields"] or None,
    )
    cn = resp.get("creditnote") or {}
    cn_id = str(cn.get("creditnote_id") or "")
    cn_no = str(cn.get("creditnote_number") or cn.get("creditnote_id") or "")
    if not cn_id:
        raise ValueError(f"Unexpected Zoho credit note response: {resp}")

    row.zoho_credit_note_id = cn_id
    row.zoho_credit_note_number = cn_no
    row.zoho_sync_status = "credited"
    row.zoho_sync_error = None
    db.commit()
    db.refresh(row)
    logger.info(
        "Zoho credit note created TMS invoice id=%s cn_id=%s",
        row.id,
        cn_id,
    )
    return row


def sync_tms_invoice_to_zoho(db: Session, invoice_id: int, *, force: bool = False) -> Invoice:
    if not zoho_receivables_enabled():
        raise ValueError("Zoho receivables integration is disabled.")
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")

    row = (
        db.query(Invoice)
        .filter(Invoice.id == invoice_id)
        .with_for_update()
        .first()
    )
    if not row:
        raise ValueError("Invoice not found")

    books_id_existing = (row.zoho_books_invoice_id or "").strip()
    if books_id_existing:
        st_heal = (row.zoho_sync_status or "").strip().lower()
        if st_heal != "synced":
            row.zoho_sync_status = "synced"
            row.zoho_sync_error = None
            db.commit()
            db.refresh(row)
        return row

    st = (row.zoho_sync_status or "").strip().lower()
    if st in ("cancelled", "credited"):
        raise ValueError(
            "This invoice was cancelled or credited in Zoho. Record a new Atlas invoice to book again."
        )
    if st == "pending":
        raise ValueError(
            "Zoho booking is already in progress. Wait a few seconds and refresh — "
            "do not book again or a duplicate invoice may be created in Zoho."
        )
    if st == "failed" and not force:
        raise ValueError(
            "Previous Zoho booking failed. Use Retry to book again, or refresh for the latest status."
        )
    if st not in ("queued", "failed", ""):
        raise ValueError(
            f"Cannot book this invoice in Zoho while sync status is '{row.zoho_sync_status}'."
        )

    row.zoho_sync_status = "pending"
    row.zoho_sync_error = None
    db.commit()
    db.refresh(row)

    try:
        ctx = _load_zoho_invoice_context(db, row)
        line_items = ctx["line_items"]
        customer_id = ctx["customer_id"]
        notes = ctx["notes"]
        ref_no = (ctx["reference_number"] or "").strip()
        custom_fields = ctx["custom_fields"]
        currency_code = ctx["currency_code"]

        inv_date = row.invoice_date.isoformat() if row.invoice_date else datetime.date.today().isoformat()
        due_date = row.payment_due_date.isoformat() if row.payment_due_date else None

        zoho_ref = ref_no[:100] if ref_no else None
        prepare_invoice_row_for_zoho_booking(row)
        db.flush()

        series_id = zoho_books_client.require_invoice_autonumber_group_id()

        resp = zoho_books_client.create_invoice(
            customer_id=customer_id,
            invoice_date=inv_date,
            due_date=due_date,
            invoice_number=None,
            reference_number=zoho_ref,
            line_items=line_items,
            notes=notes,
            # Omit place_of_supply so Zoho uses the customer's place_of_contact (GST master).
            currency_code=currency_code if currency_code != "INR" else None,
            custom_fields=custom_fields if custom_fields else None,
            autonumbergenerationgroup_id=series_id,
        )
        inv = resp.get("invoice") or {}
        books_id = str(inv.get("invoice_id") or "")
        books_number = str(inv.get("invoice_number") or inv.get("invoice_id") or "")
        if not books_id:
            raise ValueError(f"Unexpected Zoho response: {resp}")
        _mark_invoice_sync(
            row,
            status="synced",
            books_id=books_id,
            books_number=books_number,
            error=None,
        )
        _persist_zoho_customer_id_after_sync(db, row.enquiry_id, customer_id)
        if not row.zoho_invoice_date and row.invoice_date:
            row.zoho_invoice_date = row.invoice_date
        db.commit()
        db.refresh(row)
        logger.info(
            "Zoho invoice created for TMS invoice id=%s zoho_id=%s lr_no=%s notes=%s",
            row.id,
            books_id,
            ref_no or "-",
            notes[:120],
        )
        return row
    except Exception as exc:
        _mark_invoice_sync(row, status="failed", error=str(exc))
        db.commit()
        db.refresh(row)
        raise


def _normalize_irn_candidate(value: Any) -> Optional[str]:
    text = str(value or "").strip()
    if not text:
        return None
    if _IRN_HEX_RE.match(text):
        return text.lower()
    if len(text) >= 32 and " " not in text:
        return text
    return None


def extract_irn_from_zoho_payload(payload: Any) -> Optional[str]:
    """Best-effort IRN from Zoho Books invoice / e-invoice API responses."""
    if payload is None:
        return None
    if isinstance(payload, str):
        return _normalize_irn_candidate(payload)

    preferred_keys = (
        "inv_ref_num",
        "irn",
        "IRN",
        "uuid",
        "invoice_reference_number",
        "inv_ref_no",
        "einvoice_irn",
    )

    def walk(node: Any, depth: int = 0) -> Optional[str]:
        if depth > 8 or node is None:
            return None
        if isinstance(node, str):
            return _normalize_irn_candidate(node)
        if isinstance(node, list):
            for item in node:
                found = walk(item, depth + 1)
                if found:
                    return found
            return None
        if not isinstance(node, dict):
            return None
        for key in preferred_keys:
            if key in node:
                found = _normalize_irn_candidate(node.get(key))
                if found:
                    return found
        for key in ("einvoice", "einvoice_details", "invoice", "data"):
            if key in node:
                found = walk(node.get(key), depth + 1)
                if found:
                    return found
        for val in node.values():
            found = walk(val, depth + 1)
            if found:
                return found
        return None

    return walk(payload)


def _einvoice_push_benign_failure(exc: zoho_books_client.ZohoBooksError) -> bool:
    """True when push can be skipped (invoice already on IRP)."""
    msg = str(exc).lower()
    benign_fragments = (
        "already",
        "has been pushed",
        "has been e-invoiced",
        "e-invoice has already",
        "irn has been generated",
        "duplicate",
    )
    return any(fragment in msg for fragment in benign_fragments)


def _load_irn_from_zoho_invoice(zoho_id: str, errors: List[str]) -> Optional[str]:
    loaders = (
        ("einvoice", zoho_books_client.get_invoice_einvoice),
        ("invoice", zoho_books_client.get_invoice),
    )
    for loader_name, loader in loaders:
        try:
            payload = loader(zoho_id)
            irn = extract_irn_from_zoho_payload(payload)
            if irn:
                return irn
        except zoho_books_client.ZohoBooksError as exc:
            errors.append(f"{loader_name}: {exc}")
    return None


def sync_tms_invoice_irn_from_zoho(
    db: Session,
    invoice_id: int,
    *,
    force: bool = False,
) -> Tuple[Invoice, bool]:
    """
    Push e-invoice to IRP in Zoho, refresh from portal, then store IRN on invoices.irn.
    Returns (row, updated).
    """
    if not zoho_receivables_enabled():
        raise ValueError("Zoho receivables integration is disabled.")
    if not zoho_is_configured():
        raise ValueError("Zoho Books is not configured on the server.")

    row = db.query(Invoice).filter(Invoice.id == invoice_id).first()
    if not row:
        raise ValueError("Invoice not found")
    zoho_id = (row.zoho_books_invoice_id or "").strip()
    if not zoho_id:
        raise ValueError("Book this invoice in Zoho before syncing IRN.")

    st = (row.zoho_sync_status or "").strip().lower()
    if st in ("cancelled", "credited"):
        raise ValueError("Cannot sync IRN — invoice was cancelled or credited in Zoho.")

    existing = (row.irn or "").strip()
    if existing and not force:
        pass

    irn: Optional[str] = None
    fetch_errors: List[str] = []

    try:
        push_resp = zoho_books_client.push_invoice_einvoice_to_irp(zoho_id)
        irn = extract_irn_from_zoho_payload(push_resp)
        if irn:
            logger.info("IRN returned from Zoho e-invoice push invoice zoho_id=%s", zoho_id)
    except zoho_books_client.ZohoBooksError as exc:
        if _einvoice_push_benign_failure(exc):
            logger.info("Zoho e-invoice push skipped (already on IRP): %s", exc)
        else:
            fetch_errors.append(f"push: {exc}")

    if not irn:
        for attempt in range(3):
            if attempt > 0:
                time.sleep(2)
            try:
                zoho_books_client.fetch_invoice_einvoice_from_portal(zoho_id)
            except zoho_books_client.ZohoBooksError as exc:
                fetch_errors.append(f"fetch(attempt {attempt + 1}): {exc}")
            irn = _load_irn_from_zoho_invoice(zoho_id, fetch_errors)
            if irn:
                break

    if not irn:
        detail = fetch_errors[-1] if fetch_errors else "IRN not present in Zoho response yet."
        raise ValueError(
            f"No IRN found after IRP push/fetch. {detail} "
            "Check GST/e-invoice settings in Zoho Books and try again."
        )

    if existing and existing.lower() == irn.lower():
        return row, False

    if existing and existing.lower() != irn.lower() and not force:
        raise ValueError(
            "Atlas already has a different IRN. Clear it or use ?force=true to replace from Zoho."
        )

    row.irn = irn[:128]
    db.commit()
    db.refresh(row)
    logger.info("Zoho IRN synced TMS invoice id=%s irn_prefix=%s", row.id, irn[:12])
    return row, True