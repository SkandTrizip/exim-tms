"""Optional background poll: pull UTR from Zoho for bills already booked."""

from __future__ import annotations

import threading
import time

from backend.config import ZOHO_UTR_POLL_INTERVAL_MINUTES
from backend.database import SessionLocal
from backend.services.zoho_bill_utr_sync_service import sync_all_zoho_bill_utrs
from backend.services.zoho_token_service import zoho_payables_enabled
from backend.utils.logger import logger


def _poll_loop() -> None:
    interval_min = ZOHO_UTR_POLL_INTERVAL_MINUTES
    if interval_min <= 0:
        return
    while True:
        if not zoho_is_configured():
            time.sleep(60)
            continue
        db = SessionLocal()
        try:
            result = sync_all_zoho_bill_utrs(db)
            logger.info(
                "Zoho UTR poll done scanned=%s updated=%s errors=%s",
                result.scanned,
                result.updated,
                len(result.errors),
            )
        except Exception:
            logger.exception("Zoho UTR background poll failed")
        finally:
            db.close()
        time.sleep(interval_min * 60)


def start_zoho_utr_poll_thread() -> None:
    if ZOHO_UTR_POLL_INTERVAL_MINUTES <= 0:
        return
    thread = threading.Thread(target=_poll_loop, name="zoho-utr-poll", daemon=True)
    thread.start()
    logger.info(
        "Zoho UTR poll thread started (every %s minutes)",
        ZOHO_UTR_POLL_INTERVAL_MINUTES,
    )