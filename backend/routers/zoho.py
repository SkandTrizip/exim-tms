"""Zoho Books integration — bill booking from Atlas TMS payables."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import List, Optional

from backend.config import ZOHO_AUTO_BOOK_BILLS, ZOHO_BOOKS_ORG_ID, ZOHO_UTR_POLL_INTERVAL_MINUTES
from backend.database import get_db
from backend.routers.auth import get_current_user
from backend.models.user import User
from backend.services.zoho_background import (
    sync_all_zoho_utrs_async,
    sync_overhead_payment_utr_async,
    sync_shipping_payment_utr_async,
)
from backend.services.zoho_bill_sync_service import (
    sync_overhead_payment_bill,
    sync_shipping_payment_bill,
)
from backend.services.zoho_bill_utr_sync_service import (
    sync_all_zoho_bill_utrs,
    sync_overhead_payment_utr_from_zoho,
    sync_shipping_payment_utr_from_zoho,
)
from backend.services.zoho_token_service import zoho_is_configured
from backend.utils.logger import logger

router = APIRouter(prefix="/zoho", tags=["Zoho Books"])


def _require_user(user: Optional[User] = Depends(get_current_user)) -> User:
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


class ZohoBillPushResponse(BaseModel):
    payable_type: str
    payable_id: int
    zoho_bill_id: str | None = None
    zoho_bill_number: str | None = None
    zoho_sync_status: str | None = None


class ZohoUtrSyncResponse(BaseModel):
    payable_type: str
    payable_id: int
    updated: bool
    utr_values: List[str] = []
    message: str = ""


class ZohoUtrBatchSyncResponse(BaseModel):
    scanned: int
    updated: int
    unchanged: int
    errors: List[dict] = []


@router.get("/status")
def zoho_integration_status():
    """Whether Zoho credentials are present (no secrets exposed)."""
    return {
        "configured": zoho_is_configured() and bool(ZOHO_BOOKS_ORG_ID),
        "oauth_configured": zoho_is_configured(),
        "organization_id_set": bool(ZOHO_BOOKS_ORG_ID),
        "auto_book_bills": ZOHO_AUTO_BOOK_BILLS,
        "utr_poll_interval_minutes": ZOHO_UTR_POLL_INTERVAL_MINUTES,
    }


@router.post("/bills/shipping-payment/{payment_id}", response_model=ZohoBillPushResponse)
def push_shipping_payment_bill(
    payment_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    try:
        row = sync_shipping_payment_bill(db, payment_id, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho bill push failed shipping_payment id=%s", payment_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if row.zoho_bill_id:
        background_tasks.add_task(sync_shipping_payment_utr_async, row.id)
    return ZohoBillPushResponse(
        payable_type="shipping_payment",
        payable_id=row.id,
        zoho_bill_id=row.zoho_bill_id,
        zoho_bill_number=row.zoho_bill_number,
        zoho_sync_status=row.zoho_sync_status,
    )


@router.post("/bills/overhead-payment/{payment_id}", response_model=ZohoBillPushResponse)
def push_overhead_payment_bill(
    payment_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    try:
        row = sync_overhead_payment_bill(db, payment_id, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho bill push failed overhead_payment id=%s", payment_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    if row.zoho_bill_id:
        background_tasks.add_task(sync_overhead_payment_utr_async, row.id)
    return ZohoBillPushResponse(
        payable_type="overhead_payment",
        payable_id=row.id,
        zoho_bill_id=row.zoho_bill_id,
        zoho_bill_number=row.zoho_bill_number,
        zoho_sync_status=row.zoho_sync_status,
    )


@router.post("/bills/shipping-payment/{payment_id}/sync-utr", response_model=ZohoUtrSyncResponse)
def pull_shipping_payment_utr(
    payment_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    try:
        result = sync_shipping_payment_utr_from_zoho(db, payment_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho UTR pull failed shipping_payment id=%s", payment_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ZohoUtrSyncResponse(
        payable_type=result.payable_type,
        payable_id=result.payable_id,
        updated=result.updated,
        utr_values=result.utr_values,
        message=result.message,
    )


@router.post("/bills/overhead-payment/{payment_id}/sync-utr", response_model=ZohoUtrSyncResponse)
def pull_overhead_payment_utr(
    payment_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    try:
        result = sync_overhead_payment_utr_from_zoho(db, payment_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho UTR pull failed overhead_payment id=%s", payment_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ZohoUtrSyncResponse(
        payable_type=result.payable_type,
        payable_id=result.payable_id,
        updated=result.updated,
        utr_values=result.utr_values,
        message=result.message,
    )


@router.post("/bills/sync-utr", response_model=ZohoUtrBatchSyncResponse)
def pull_all_bill_utrs(
    background_tasks: BackgroundTasks,
    limit: int = 200,
    async_run: bool = False,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    if async_run:
        background_tasks.add_task(sync_all_zoho_utrs_async)
        return ZohoUtrBatchSyncResponse(scanned=0, updated=0, unchanged=0, errors=[])
    try:
        batch = sync_all_zoho_bill_utrs(db, limit=min(limit, 500))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho UTR bulk pull failed")
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ZohoUtrBatchSyncResponse(
        scanned=batch.scanned,
        updated=batch.updated,
        unchanged=batch.unchanged,
        errors=batch.errors,
    )