from sqlalchemy.orm import Session, joinedload
from backend.models.quote import Quote, QuoteContainer, QuoteCharge
from backend.models.enquiry import Enquiry
from backend.models.shipment_status import ShipmentStatus
from backend.models.document import ShipmentDocument
from backend.models.invoice import Invoice
from backend.models.final_quote import FinalQuote
from backend.schemas.quote import QuoteCreate, QuoteUpdate
from typing import List, Optional, Tuple
from fastapi import HTTPException
import datetime
import json
from backend.constants.quote_remarks import validate_quote_remarks
from backend.utils.logger import logger
from backend.utils.hsn_sac import resolve_hsn_sac

def _load_quote_full(db: Session, quote_id: int) -> Optional[Quote]:
    return (
        db.query(Quote)
        .options(
            joinedload(Quote.containers).joinedload(QuoteContainer.charges)
        )
        .filter(Quote.id == quote_id)
        .first()
    )


def _quote_to_snapshot_dict(quote: Quote) -> dict:
    containers = []
    for c in sorted(quote.containers, key=lambda x: (x.container_sequence or 0, x.id or 0)):
        charges = []
        for ch in sorted(c.charges, key=lambda x: (x.charge_sequence or 0, x.id or 0)):
            qty = ch.quantity or 0
            rate = ch.rate or 0
            ex = ch.exchange_rate or 1
            curr = (ch.currency or "INR").upper()
            inr = qty * rate * ex if curr != "INR" else qty * rate
            vendor = ch.vendor_rate if ch.vendor_rate is not None else ch.rate
            # Prefer shipping-line ROE when client ROE is missing or placeholder 1 on non-INR
            vendor_ex = ch.vendor_exchange_rate
            if vendor_ex is None or (curr != "INR" and float(vendor_ex or 0) == 1.0 and float(ex or 1) != 1.0):
                vendor_ex = ex
            vendor_tot = qty * (vendor or 0)
            vendor_inr = vendor_tot * vendor_ex if curr != "INR" else vendor_tot
            charges.append({
                "charge_description": ch.charge_description,
                "account_type": ch.account_type,
                "currency": ch.currency,
                "charged_on": ch.charged_on,
                "quantity": ch.quantity,
                "rate": ch.rate,
                "exchange_rate": ch.exchange_rate,
                "vendor_rate": ch.vendor_rate,
                "vendor_exchange_rate": vendor_ex,
                "shipping_line_inr": round(inr, 2),
                "client_rate_inr": round(vendor_inr, 2),
            })
        containers.append({
            "container_type": c.container_type,
            "container_sequence": c.container_sequence,
            "charges": charges,
        })
    return {
        "quote_id": quote.id,
        "quote_name": quote.quote_name,
        "shipping_line": quote.shipping_line,
        "total_origin_charges_inr": quote.total_origin_charges_inr,
        "final_quote_inr": quote.final_quote_inr,
        "containers": containers,
        "snapshotted_at": datetime.datetime.utcnow().isoformat(),
    }


def ensure_initial_snapshot(db: Session, quote: Quote) -> None:
    """Persist a one-time snapshot of the accepted quote for tracking comparisons."""
    if quote.initial_quote_snapshot:
        return
    full = _load_quote_full(db, quote.id)
    if not full:
        return
    quote.initial_quote_snapshot = json.dumps(_quote_to_snapshot_dict(full))
    quote.updated_at = datetime.datetime.utcnow()
    db.commit()
    db.refresh(quote)


def get_initial_snapshot_dict(quote: Quote) -> Optional[dict]:
    if not quote.initial_quote_snapshot:
        return None
    try:
        return json.loads(quote.initial_quote_snapshot)
    except json.JSONDecodeError:
        logger.warning(f"Invalid initial_quote_snapshot JSON for quote {quote.id}")
        return None


def get_final_snapshot_dict(quote: Quote) -> Optional[dict]:
    if not quote.final_quote_snapshot:
        return None
    try:
        return json.loads(quote.final_quote_snapshot)
    except json.JSONDecodeError:
        logger.warning(f"Invalid final_quote_snapshot JSON for quote {quote.id}")
        return None


def get_initial_snapshot_for_api(db: Session, quote_id: int) -> dict:
    quote = _load_quote_full(db, quote_id)
    if not quote:
        raise HTTPException(status_code=404, detail="Quote not found")
    if quote.status != "accepted":
        raise HTTPException(status_code=400, detail="Initial snapshot is only available for accepted quotes")
    ensure_initial_snapshot(db, quote)
    db.refresh(quote)
    snapshot = get_initial_snapshot_dict(quote)
    return {"snapshot": snapshot, "quote_id": quote_id}


def get_final_snapshot_for_api(db: Session, quote_id: int) -> dict:
    quote = _load_quote_full(db, quote_id)
    if not quote:
        raise HTTPException(status_code=404, detail="Quote not found")
    if quote.status != "accepted":
        raise HTTPException(status_code=400, detail="Final snapshot is only available for accepted quotes")
    ensure_initial_snapshot(db, quote)
    db.refresh(quote)
    snapshot = get_final_snapshot_dict(quote)
    initial = get_initial_snapshot_dict(quote)
    return {
        "snapshot": snapshot,
        "initial_snapshot": initial,
        "quote_id": quote_id,
        "has_final": snapshot is not None,
    }


def generate_quote_number(db: Session, enquiry_id: int) -> str:
    """Generate a unique quote number based on enquiry and sequence"""
    enquiry = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="Enquiry not found")
    
    # Count existing quotes for this enquiry
    quote_count = db.query(Quote).filter(Quote.enquiry_id == enquiry_id).count()
    
    # Format: ENQ_NUMBER-Q001, ENQ_NUMBER-Q002, etc.
    quote_number = f"{enquiry.enquiry_number}-Q{str(quote_count + 1).zfill(3)}"
    logger.info(f"Generated quote number {quote_number} for enquiry_id={enquiry_id}")
    return quote_number


def create_quote(db: Session, quote_data: QuoteCreate) -> Quote:
    """Create a new quote with containers and charges"""
    
    # Verify enquiry exists
    enquiry = db.query(Enquiry).filter(Enquiry.id == quote_data.enquiry_id).first()
    if not enquiry:
        logger.error(f"Failed to create quote: Enquiry {quote_data.enquiry_id} not found")
        raise HTTPException(status_code=404, detail="Enquiry not found")
    
    # Generate quote number
    quote_number = generate_quote_number(db, quote_data.enquiry_id)
    
    # Create quote
    db_quote = Quote(
        enquiry_id=quote_data.enquiry_id,
        quote_number=quote_number,
        quote_name=quote_data.quote_name,
        place_of_receipt=quote_data.place_of_receipt,
        port_of_loading=quote_data.port_of_loading,
        port_of_discharge=quote_data.port_of_discharge,
        final_place_of_delivery=quote_data.final_place_of_delivery,
        shipping_line=quote_data.shipping_line,
        incoterm=quote_data.incoterm,
        rate_currency=quote_data.rate_currency,
        transit_time_days=quote_data.transit_time_days,
        rate_validity_date=quote_data.rate_validity_date,
        destination_free_days=quote_data.destination_free_days,
        total_origin_charges_inr=quote_data.total_origin_charges_inr,
        total_destination_charges_usd=quote_data.total_destination_charges_usd,
        final_quote_inr=quote_data.final_quote_inr,
        status=quote_data.status
    )
    
    db.add(db_quote)
    db.flush()  # Get the quote ID
    
    # Initialize totals
    quote_total_origin_inr = 0.0
    quote_total_dest_usd = 0.0 # Keeping this field but might need review if it stores INR
    quote_final_inr = 0.0

    # Create containers and charges
    for container_seq, container_data in enumerate(quote_data.containers):
        db_container = QuoteContainer(
            quote_id=db_quote.id,
            enquiry_id=db_quote.enquiry_id,
            container_type=container_data.container_type,
            container_sequence=container_seq,
        )
        db.add(db_container)
        db.flush()  # Get the container ID
        
        # Create charges for this container
        for seq, charge_data in enumerate(container_data.charges):
            # Calculate totals if not provided
            calculated_total = charge_data.quantity * charge_data.rate
            calculated_inr = calculated_total * charge_data.exchange_rate

            db_charge = QuoteCharge(
                container_id=db_container.id,
                quote_id=db_quote.id,
                enquiry_id=db_quote.enquiry_id,
                charge_description=charge_data.charge_description,
                account_type=charge_data.account_type,
                currency=charge_data.currency,
                charged_on=charge_data.charged_on,
                quantity=charge_data.quantity,
                rate=charge_data.rate,
                total_amount=calculated_total,
                exchange_rate=charge_data.exchange_rate,
                final_inr_amount=calculated_inr,
                vendor_rate=charge_data.vendor_rate,
                vendor_exchange_rate=charge_data.vendor_exchange_rate,
                charge_sequence=seq,  # preserve row order
                hsn_sac=resolve_hsn_sac(
                    charge_data.charge_description,
                    charge_data.hsn_sac,
                ),
            )
            db.add(db_charge)

            # Update quote totals
            if charge_data.account_type == "On Your Account":
                quote_total_origin_inr += calculated_inr
                quote_final_inr += calculated_inr
            else:
                # Assuming destination charges
                # Note: Currently storing USD/Foreign amount in total_destination_charges_usd 
                # or should it be INR? Based on field name it says USD, but frontend shows INR.
                # For now, let's store the INR value in final_quote_inr logic if applicable, 
                # but 'total_destination_charges_usd' might be misleading if we store INR.
                # Use calculated_total if currency is USD? 
                # Let's just track the INR sum for now as the user cares about the PDF "Grand Total" which is usually Origin charges.
                pass
    
    # Update quote totals
    db_quote.total_origin_charges_inr = quote_total_origin_inr
    db_quote.final_quote_inr = quote_final_inr

    try:
        db.commit()
        db.refresh(db_quote)
    except Exception:
        db.rollback()
        raise
    logger.info(f"Quote {db_quote.quote_number} created successfully with ID {db_quote.id}")
    return db_quote


def get_quote_by_id(db: Session, quote_id: int) -> Optional[Quote]:
    """Get a quote by ID with all related data"""
    return _load_quote_full(db, quote_id)


def enquiry_has_accepted_quote(db: Session, enquiry_id: int) -> bool:
    """True when this enquiry has a confirmed (accepted) quote."""
    return (
        db.query(Quote.id)
        .filter(Quote.enquiry_id == enquiry_id, Quote.status == "accepted")
        .first()
        is not None
    )


def get_quotes_by_enquiry(db: Session, enquiry_id: int) -> List[Quote]:
    """Get all quotes for a specific enquiry with containers and charges eager-loaded."""
    return (
        db.query(Quote)
        .options(joinedload(Quote.containers).joinedload(QuoteContainer.charges))
        .filter(Quote.enquiry_id == enquiry_id)
        .order_by(Quote.created_at.desc())
        .all()
    )


def get_all_quotes(db: Session, skip: int = 0, limit: int = 100) -> List[Quote]:
    """Get all quotes with pagination and related data eager-loaded."""
    safe_limit = max(1, min(limit, 10_000))
    safe_skip = max(0, skip)
    return (
        db.query(Quote)
        .options(joinedload(Quote.containers).joinedload(QuoteContainer.charges))
        .order_by(Quote.created_at.desc())
        .offset(safe_skip)
        .limit(safe_limit)
        .all()
    )


def update_quote(db: Session, quote_id: int, quote_data: QuoteUpdate) -> Quote:
    """Update an existing quote"""
    db_quote = db.query(Quote).filter(Quote.id == quote_id).first()
    if not db_quote:
        raise HTTPException(status_code=404, detail="Quote not found")

    if db_quote.status == "accepted":
        raise HTTPException(
            status_code=403,
            detail="Accepted quotes are locked. Update the final quote from Tracking after SI is submitted.",
        )
    
    # Update basic fields
    update_data = quote_data.dict(exclude_unset=True, exclude={'containers'})
    for field, value in update_data.items():
        setattr(db_quote, field, value)
    
    db_quote.updated_at = datetime.datetime.utcnow()
    
    # If containers are provided, replace all containers and charges
    if quote_data.containers is not None:
        # Delete existing charges and containers 
        # (Explicitly delete charges first because bulk delete doesn't trigger Python-side cascades)
        db.query(QuoteCharge).filter(QuoteCharge.quote_id == quote_id).delete()
        db.query(QuoteContainer).filter(QuoteContainer.quote_id == quote_id).delete()
        
        quote_total_origin_inr = 0.0
        quote_final_inr = 0.0
        
        # Create new containers and charges
        for container_seq, container_data in enumerate(quote_data.containers):
            db_container = QuoteContainer(
                quote_id=db_quote.id,
                enquiry_id=db_quote.enquiry_id,
                container_type=container_data.container_type,
                container_sequence=container_seq,
            )
            db.add(db_container)
            db.flush()
            
            for seq, charge_data in enumerate(container_data.charges):
                # Calculate totals
                calculated_total = charge_data.quantity * charge_data.rate
                calculated_inr = calculated_total * charge_data.exchange_rate

                db_charge = QuoteCharge(
                    container_id=db_container.id,
                    quote_id=db_quote.id,
                    enquiry_id=db_quote.enquiry_id,
                    charge_description=charge_data.charge_description,
                    account_type=charge_data.account_type,
                    currency=charge_data.currency,
                    charged_on=charge_data.charged_on,
                    quantity=charge_data.quantity,
                    rate=charge_data.rate,
                    total_amount=calculated_total,
                    exchange_rate=charge_data.exchange_rate,
                    final_inr_amount=calculated_inr,
                    vendor_rate=charge_data.vendor_rate,
                    vendor_exchange_rate=charge_data.vendor_exchange_rate,
                    charge_sequence=seq,
                    hsn_sac=resolve_hsn_sac(
                        charge_data.charge_description,
                        charge_data.hsn_sac,
                    ),
                )
                db.add(db_charge)

                # Update quote totals
                if charge_data.account_type == "On Your Account":
                    quote_total_origin_inr += calculated_inr
                    quote_final_inr += calculated_inr
        
        # Update quote totals
        db_quote.total_origin_charges_inr = quote_total_origin_inr
        db_quote.final_quote_inr = quote_final_inr

    try:
        db.commit()
        db.refresh(db_quote)
    except Exception:
        db.rollback()
        raise
    return db_quote


def quote_delete_block_reason(
    *,
    status: Optional[str],
    enquiry_stage: Optional[int],
    has_documents: bool,
    has_invoices: bool,
    has_final_quote: bool,
) -> Optional[str]:
    """Why this quote must not be deleted, or None if a draft may still be removed."""
    if str(status or "").strip().lower() == "accepted":
        return "Confirmed quotes cannot be deleted."
    if (enquiry_stage or 1) >= 3:
        return "Quotes cannot be deleted after the job is in tracking or operations."
    if has_documents:
        return "Quotes with shipment documents cannot be deleted."
    if has_invoices:
        return "Quotes with invoices cannot be deleted."
    if has_final_quote:
        return "Quotes with a final (post-SI) quote cannot be deleted."
    return None


def delete_quote(db: Session, quote_id: int) -> bool:
    """Delete a draft quote. Confirmed / in-progress jobs are locked."""
    db_quote = db.query(Quote).filter(Quote.id == quote_id).first()
    if not db_quote:
        raise HTTPException(status_code=404, detail="Quote not found")

    enquiry = db.query(Enquiry).filter(Enquiry.id == db_quote.enquiry_id).first()
    has_documents = (
        db.query(ShipmentDocument.id)
        .filter(
            (ShipmentDocument.quote_id == quote_id)
            | (ShipmentDocument.enquiry_id == db_quote.enquiry_id)
        )
        .first()
        is not None
    )
    has_invoices = (
        db.query(Invoice.id)
        .filter(Invoice.enquiry_id == db_quote.enquiry_id)
        .first()
        is not None
    )
    has_final_quote = (
        db.query(FinalQuote.id)
        .filter(FinalQuote.source_quote_id == quote_id)
        .first()
        is not None
    )
    block = quote_delete_block_reason(
        status=db_quote.status,
        enquiry_stage=enquiry.stage if enquiry else 1,
        has_documents=has_documents,
        has_invoices=has_invoices,
        has_final_quote=has_final_quote,
    )
    if block:
        logger.warning("Refused delete of quote ID %s: %s", quote_id, block)
        raise HTTPException(status_code=403, detail=block)

    db.delete(db_quote)
    db.commit()
    logger.info("Deleted draft quote ID %s", quote_id)
    return True


def _charge_amounts(quantity: float, rate: float, exchange_rate: float) -> Tuple[float, float]:
    """Return (total_amount, final_inr_amount) using the same formula as quote create/update."""
    qty = float(quantity or 0)
    rt = float(rate or 0)
    ex = float(exchange_rate or 1)
    total = qty * rt
    return total, total * ex


def sync_per_container_quantities(
    db: Session,
    enquiry_id: int,
    container_count: int,
    *,
    commit: bool = False,
) -> int:
    """
    Set quantity on all Per Container charge lines for an enquiry's quotes.
    Recalculates charge totals and quote header totals. Does not commit unless commit=True.
    Returns the number of charge rows updated.
    """
    try:
        new_qty = int(container_count)
    except (TypeError, ValueError):
        return 0
    if new_qty < 1:
        return 0

    charges = (
        db.query(QuoteCharge)
        .filter(QuoteCharge.enquiry_id == enquiry_id)
        .all()
    )
    if not charges:
        return 0

    touched_quote_ids = set()
    updated = 0

    for ch in charges:
        if (ch.charged_on or "").strip().lower() != "per container":
            continue
        if float(ch.quantity or 0) == float(new_qty):
            continue
        total, inr = _charge_amounts(new_qty, ch.rate, ch.exchange_rate)
        ch.quantity = float(new_qty)
        ch.total_amount = total
        ch.final_inr_amount = inr
        touched_quote_ids.add(ch.quote_id)
        updated += 1

    if not touched_quote_ids:
        return 0

    # Recalculate header totals from in-memory charge set (no extra charge queries).
    origin_by_quote = {qid: 0.0 for qid in touched_quote_ids}
    for ch in charges:
        if ch.quote_id not in origin_by_quote:
            continue
        if ch.account_type == "On Your Account":
            origin_by_quote[ch.quote_id] += float(ch.final_inr_amount or 0)

    quotes = db.query(Quote).filter(Quote.id.in_(touched_quote_ids)).all()
    now = datetime.datetime.utcnow()
    for quote in quotes:
        origin_inr = origin_by_quote.get(quote.id, 0.0)
        quote.total_origin_charges_inr = origin_inr
        quote.final_quote_inr = origin_inr
        quote.updated_at = now

    if commit:
        db.commit()

    logger.info(
        "Synced Per Container qty to %s for enquiry %s (%s charge(s), %s quote(s))",
        new_qty,
        enquiry_id,
        updated,
        len(touched_quote_ids),
    )
    return updated


def update_quote_status(
    db: Session,
    quote_id: int,
    status: str,
    remarks_reason: Optional[str] = None,
    remarks_other: Optional[str] = None,
) -> Quote:
    """Update only the status of a quote"""
    db_quote = _load_quote_full(db, quote_id)
    if not db_quote:
        raise HTTPException(status_code=404, detail="Quote not found")

    current = str(db_quote.status or "").strip().lower()
    incoming = str(status or "").strip().lower()
    if current == "accepted" and incoming != "accepted":
        raise HTTPException(
            status_code=403,
            detail="Confirmed quotes cannot have their status changed.",
        )

    if status == "accepted":
        if remarks_reason:
            try:
                remarks_reason, remarks_other = validate_quote_remarks(remarks_reason, remarks_other)
            except ValueError as e:
                raise HTTPException(status_code=400, detail=str(e))
        else:
            remarks_reason, remarks_other = None, None
        db_quote.accepted_remarks_reason = remarks_reason
        db_quote.accepted_remarks_other = remarks_other

    db_quote.status = status
    db_quote.updated_at = datetime.datetime.utcnow()

    if status == "accepted":
        # Move enquiry into operations so it appears in Tracking / Finance lists.
        enquiry = db.query(Enquiry).filter(Enquiry.id == db_quote.enquiry_id).first()
        if enquiry and (enquiry.stage or 1) < 3:
            enquiry.stage = 3
            logger.info(f"Enquiry {enquiry.id} stage set to 3 after quote {quote_id} accepted")

        try:
            from backend.services.enquiry_economics_service import sync_enquiry_economics

            sync_enquiry_economics(db, db_quote.enquiry_id, commit=False)
        except Exception as e:
            logger.warning(
                "Could not sync enquiry economics after quote %s accepted: %s",
                quote_id,
                e,
            )

    db.commit()
    db.refresh(db_quote)
    return db_quote
