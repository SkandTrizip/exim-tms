from sqlalchemy.orm import Session
from backend.models.shipment_status import ShipmentStatus
from datetime import datetime
import json
from backend.utils.logger import logger

def update_shipment_status(db: Session, enquiry_id: int, status_data: dict):
    """
    Update or create shipment status checklist for an enquiry.
    """
    from backend.services.quote_service import enquiry_has_accepted_quote

    if not enquiry_has_accepted_quote(db, enquiry_id):
        raise ValueError("Tracking is available only after the quote is confirmed.")

    # Check if a status record already exists
    status = db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()
    
    if not status:
        logger.info(f"Creating new shipment status for enquiry ID {enquiry_id}")
        status = ShipmentStatus(enquiry_id=enquiry_id)
        db.add(status)
    else:
        logger.info(f"Updating existing shipment status for enquiry ID {enquiry_id}")
    
    # Map checklist items to model fields
    field_mapping = {
        'booking_confirmed': 'booking_confirmed',
        'booking_placed': 'booking_placed',
        'booking_finalized': 'booking_finalized',
        'container_picked': 'container_picked',
        'stuffing_done': 'stuffing_done',
        'container_gated': 'container_gated',
        'draft_si': 'draft_si',
        'si_submitted': 'si_submitted',
        'form13': 'form13',
        'shipping_bill': 'shipping_bill',
        'sob': 'sob',
        'shipping_invoice': 'shipping_invoice',
        'bl_received': 'bl_received',
        'origin_cert': 'origin_cert',
        'customs_decl': 'customs_decl',
        'insurance_cert': 'insurance_cert'
    }
    
    cleared = []
    for key, field in field_mapping.items():
        if key in status_data:
            item_data = status_data[key]
            # Only an explicit {"checked": false} may clear a milestone.
            if not isinstance(item_data, dict) or 'checked' not in item_data:
                continue
            if item_data.get('checked'):
                # Convert date string to datetime if possible, otherwise use current time
                date_str = item_data.get('date')
                try:
                    if date_str and date_str != '-':
                        if key == 'sob':
                            # SOB uses HTML date input (YYYY-MM-DD)
                            setattr(status, field, datetime.strptime(date_str, "%Y-%m-%d"))
                        else:
                            # Expected format: "18 Feb 2026, 17:46"
                            setattr(status, field, datetime.strptime(date_str, "%d %b %y, %H:%M"))
                    elif item_data.get('checked'):
                        setattr(status, field, datetime.now())
                except (ValueError, TypeError):
                    # Fallback to current time if parsing fails
                    setattr(status, field, datetime.now())
            else:
                if getattr(status, field, None) is not None:
                    cleared.append(f"{field} (was {getattr(status, field)})")
                setattr(status, field, None)
                if field == "shipping_invoice":
                    status.shipping_invoice_approved_at = None
                    status.shipping_invoice_approved_by = None

    if cleared:
        logger.warning("Enquiry %s milestones cleared: %s", enquiry_id, ", ".join(cleared))

    # Map extra metadata fields if provided
    metadata_fields = [
        'si_number', 'consignee', 'port_of_origin', 
        'final_destination', 'vessel', 'voyage', 'master_number', 'container_number',
        'pay_line', 'inv_raised', 'pay_client',
        'utr_number', 'payment_date', 'payment_amount'
    ]
    
    datetime_meta = {'pay_line', 'inv_raised', 'pay_client'}
    for field in metadata_fields:
        if field not in status_data:
            continue
        val = status_data[field]
        if field in datetime_meta:
            if val:
                try:
                    setattr(status, field, datetime.fromisoformat(val.replace('Z', '+00:00')))
                except Exception:
                    setattr(status, field, datetime.now())
            else:
                setattr(status, field, None)
        else:
            # Always persist text metadata (including empty strings to allow clearing)
            setattr(status, field, val if val is not None else None)

    # Handle Date fields in metadata (etd, eta, payment_date)
    for field in ['etd', 'eta', 'payment_date']:
        if field in status_data and status_data[field]:
            try:
                # Expecting YYYY-MM-DD from HTML date input
                setattr(status, field, datetime.strptime(status_data[field], "%Y-%m-%d"))
            except (ValueError, TypeError):
                pass

    # Confirmed quotes belong in operations; never promote an unconfirmed sale.
    from backend.models.enquiry import Enquiry
    enquiry = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if enquiry and (enquiry.stage or 1) < 3:
        enquiry.stage = 3
        logger.info(f"Enquiry {enquiry_id} stage set to 3 after tracking status update")

    # Keep enquiry_economics in sync for analytics.
    # Full sync on SI (creates row from accepted quote if missing); SOB only needs dates.
    if 'si_submitted' in status_data:
        try:
            from backend.services.enquiry_economics_service import sync_enquiry_economics
            sync_enquiry_economics(db, enquiry_id, commit=False)
        except Exception as e:
            logger.warning(
                f"Could not sync enquiry economics after SI for enquiry {enquiry_id}: {e}"
            )
    elif 'sob' in status_data:
        try:
            from backend.services.enquiry_economics_service import (
                sync_enquiry_economics_milestone_dates,
            )
            sync_enquiry_economics_milestone_dates(db, enquiry_id, commit=False)
        except Exception as e:
            logger.warning(
                f"Could not sync economics milestone dates for enquiry {enquiry_id}: {e}"
            )

    db.commit()
    db.refresh(status)
    logger.info(f"Successfully processed shipment status for enquiry ID {enquiry_id}")
    return status

def get_shipment_status(db: Session, enquiry_id: int):
    """Get status record for an enquiry"""
    return db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()


def toggle_booking_cancelled(db: Session, enquiry_id: int) -> ShipmentStatus:
    """
    Toggle booking-cancelled on an operational trip.
    Freight economics are recomputed (overheads only when cancelled).
    """
    from backend.models.enquiry import Enquiry

    enquiry = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if not enquiry:
        raise ValueError("Enquiry not found")
    if enquiry.is_void:
        raise ValueError("Cannot change booking status on a void enquiry.")
    if (enquiry.stage or 1) < 3:
        raise ValueError("Booking cancellation applies only after the trip is in operations.")

    status = db.query(ShipmentStatus).filter(ShipmentStatus.enquiry_id == enquiry_id).first()
    if not status:
        status = ShipmentStatus(enquiry_id=enquiry_id)
        db.add(status)

    if status.booking_cancelled_at:
        status.booking_cancelled_at = None
        logger.info(f"Booking restored for enquiry ID {enquiry_id}")
    else:
        status.booking_cancelled_at = datetime.utcnow()
        logger.info(f"Booking marked cancelled for enquiry ID {enquiry_id}")

    db.commit()
    db.refresh(status)

    try:
        from backend.services.enquiry_economics_service import sync_enquiry_economics

        sync_enquiry_economics(db, enquiry_id, commit=True)
    except Exception as e:
        logger.warning(
            f"Could not sync enquiry economics after booking cancel toggle {enquiry_id}: {e}"
        )

    return status
