"""Background Zoho bill pushes (separate DB session per task)."""

from backend.database import SessionLocal
from backend.services.zoho_bill_sync_service import (
    sync_overhead_payment_bill,
    sync_shipping_payment_bill,
)
from backend.services.zoho_bill_utr_sync_service import (
    sync_overhead_payment_utr_from_zoho,
    sync_shipping_payment_utr_from_zoho,
)
from backend.utils.logger import logger


def push_tms_invoice_to_zoho_async(invoice_id: int) -> None:
    db = SessionLocal()
    try:
        from backend.services.zoho_invoice_sync_service import sync_tms_invoice_to_zoho

        sync_tms_invoice_to_zoho(db, invoice_id)
    except Exception as exc:
        logger.exception("Background Zoho invoice failed for TMS invoice id=%s", invoice_id)
        try:
            from backend.models.invoice import Invoice
            from backend.services.zoho_invoice_sync_service import _mark_invoice_sync

            row = db.query(Invoice).filter(Invoice.id == invoice_id).first()
            if not row:
                return
            st = (row.zoho_sync_status or "").strip().lower()
            if st in ("synced", "cancelled", "credited"):
                return
            if st != "failed":
                _mark_invoice_sync(row, status="failed", error=str(exc))
                db.commit()
        except Exception:
            logger.exception(
                "Could not mark Zoho failure on TMS invoice id=%s", invoice_id
            )
    finally:
        db.close()


def push_shipping_payment_bill_async(payment_id: int) -> None:
    db = SessionLocal()
    try:
        sync_shipping_payment_bill(db, payment_id)
    except Exception:
        logger.exception("Background Zoho bill failed for shipping_payment id=%s", payment_id)
    finally:
        db.close()


def push_overhead_payment_bill_async(payment_id: int) -> None:
    db = SessionLocal()
    try:
        sync_overhead_payment_bill(db, payment_id)
    except Exception:
        logger.exception("Background Zoho bill failed for overhead_payment id=%s", payment_id)
    finally:
        db.close()


def sync_shipping_payment_utr_async(payment_id: int) -> None:
    db = SessionLocal()
    try:
        sync_shipping_payment_utr_from_zoho(db, payment_id)
    except Exception:
        logger.exception("Background Zoho UTR sync failed shipping_payment id=%s", payment_id)
    finally:
        db.close()


def sync_overhead_payment_utr_async(payment_id: int) -> None:
    db = SessionLocal()
    try:
        sync_overhead_payment_utr_from_zoho(db, payment_id)
    except Exception:
        logger.exception("Background Zoho UTR sync failed overhead_payment id=%s", payment_id)
    finally:
        db.close()


def sync_all_zoho_utrs_async() -> None:
    db = SessionLocal()
    try:
        from backend.services.zoho_bill_utr_sync_service import sync_all_zoho_bill_utrs

        sync_all_zoho_bill_utrs(db)
    except Exception:
        logger.exception("Background Zoho UTR bulk sync failed")
    finally:
        db.close()