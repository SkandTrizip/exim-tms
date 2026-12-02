"""Zoho Books integration — bill booking from Atlas TMS payables."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from backend.config import ZOHO_AUTO_BOOK_BILLS, ZOHO_BOOKS_ORG_ID
from backend.database import get_db
from backend.models.finance import OverheadPayment, ShippingPayment
from typing import Optional
from backend.routers.auth import get_current_user
from backend.models.user import User
from backend.services.zoho_bill_sync_service import (
    sync_overhead_payment_bill,
    sync_shipping_payment_bill,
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


@router.get("/status")
def zoho_integration_status():
    """Whether Zoho credentials are present (no secrets exposed)."""
    return {
        "configured": zoho_is_configured() and bool(ZOHO_BOOKS_ORG_ID),
        "oauth_configured": zoho_is_configured(),
        "organization_id_set": bool(ZOHO_BOOKS_ORG_ID),
        "auto_book_bills": ZOHO_AUTO_BOOK_BILLS,
    }


@router.post("/bills/shipping-payment/{payment_id}", response_model=ZohoBillPushResponse)
def push_shipping_payment_bill(
    payment_id: int,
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
    return ZohoBillPushResponse(
        payable_type="overhead_payment",
        payable_id=row.id,
        zoho_bill_id=row.zoho_bill_id,
        zoho_bill_number=row.zoho_bill_number,
        zoho_sync_status=row.zoho_sync_status,
    )