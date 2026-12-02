"""Background Zoho bill pushes (separate DB session per task)."""

from backend.database import SessionLocal
from backend.services.zoho_bill_sync_service import (
    sync_overhead_payment_bill,
    sync_shipping_payment_bill,
)
from backend.utils.logger import logger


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