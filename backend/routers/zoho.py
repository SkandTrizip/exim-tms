"""Zoho Books integration — bill booking from Atlas TMS payables."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import List, Optional

from backend.config import (
    ZOHO_AUTO_BOOK_BILLS,
    ZOHO_AUTO_BOOK_INVOICES,
    ZOHO_BOOKS_ORG_ID,
    ZOHO_PAYABLES_ENABLED,
    ZOHO_RECEIVABLES_ENABLED,
    ZOHO_UTR_POLL_INTERVAL_MINUTES,
)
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
from backend.services.zoho_invoice_sync_service import (
    create_credit_note_for_tms_invoice,
    sync_tms_invoice_to_zoho,
    void_tms_invoice_in_zoho,
)
from backend.services.zoho_token_service import (
    zoho_is_configured,
    zoho_payables_enabled,
    zoho_receivables_enabled,
)
from backend.utils.logger import logger

router = APIRouter(prefix="/zoho", tags=["Zoho Books"])


def _require_user(user: Optional[User] = Depends(get_current_user)) -> User:
    if not user:
        raise HTTPException(status_code=401, detail="Not authenticated")
    return user


def _require_payables_enabled() -> None:
    if not zoho_payables_enabled():
        raise HTTPException(
            status_code=403,
            detail="Zoho payables integration is disabled.",
        )


def _require_receivables_enabled() -> None:
    if not zoho_receivables_enabled():
        raise HTTPException(
            status_code=403,
            detail="Zoho receivables integration is disabled.",
        )


class ZohoBillPushResponse(BaseModel):
    payable_type: str
    payable_id: int
    zoho_bill_id: str | None = None
    zoho_bill_number: str | None = None
    zoho_sync_status: str | None = None


class ZohoInvoicePushResponse(BaseModel):
    invoice_id: int
    zoho_books_invoice_id: str | None = None
    zoho_invoice_number: str | None = None
    zoho_sync_status: str | None = None
    notes_preview: str | None = None
    zoho_credit_note_id: str | None = None
    zoho_credit_note_number: str | None = None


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
        "payables_enabled": zoho_payables_enabled(),
        "payables_feature_flag": ZOHO_PAYABLES_ENABLED,
        "auto_book_bills": ZOHO_AUTO_BOOK_BILLS and ZOHO_PAYABLES_ENABLED,
        "receivables_enabled": zoho_receivables_enabled(),
        "receivables_feature_flag": ZOHO_RECEIVABLES_ENABLED,
        "auto_book_invoices": ZOHO_AUTO_BOOK_INVOICES and ZOHO_RECEIVABLES_ENABLED,
        "utr_poll_interval_minutes": ZOHO_UTR_POLL_INTERVAL_MINUTES,
    }


@router.post("/invoices/atlas/{invoice_id}", response_model=ZohoInvoicePushResponse)
def push_atlas_invoice_to_zoho(
    invoice_id: int,
    force: bool = False,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    """Book a recorded TMS invoice in Zoho Books (AR). Notes: origin→dest, vessel, master no."""
    _require_receivables_enabled()
    from backend.services.zoho_invoice_sync_service import (
        _receivable_notes_for_enquiry,
    )

    try:
        row = sync_tms_invoice_to_zoho(db, invoice_id, force=force)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho invoice push failed TMS invoice id=%s", invoice_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    notes_preview = _receivable_notes_for_enquiry(db, row.enquiry_id)
    return ZohoInvoicePushResponse(
        invoice_id=row.id,
        zoho_books_invoice_id=row.zoho_books_invoice_id,
        zoho_invoice_number=row.zoho_invoice_number,
        zoho_sync_status=row.zoho_sync_status,
        notes_preview=notes_preview,
        zoho_credit_note_id=getattr(row, "zoho_credit_note_id", None),
        zoho_credit_note_number=getattr(row, "zoho_credit_note_number", None),
    )


@router.post("/invoices/atlas/{invoice_id}/void", response_model=ZohoInvoicePushResponse)
def void_atlas_invoice_in_zoho(
    invoice_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    """Cancel (void) the Zoho Books invoice linked to this Atlas invoice."""
    _require_receivables_enabled()
    try:
        row = void_tms_invoice_in_zoho(db, invoice_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho void failed TMS invoice id=%s", invoice_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ZohoInvoicePushResponse(
        invoice_id=row.id,
        zoho_books_invoice_id=row.zoho_books_invoice_id,
        zoho_invoice_number=row.zoho_invoice_number,
        zoho_sync_status=row.zoho_sync_status,
    )


@router.post("/invoices/atlas/{invoice_id}/credit-note", response_model=ZohoInvoicePushResponse)
def credit_note_for_atlas_invoice(
    invoice_id: int,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    """Raise a full credit note in Zoho against the booked invoice."""
    _require_receivables_enabled()
    try:
        row = create_credit_note_for_tms_invoice(db, invoice_id)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Zoho credit note failed TMS invoice id=%s", invoice_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    return ZohoInvoicePushResponse(
        invoice_id=row.id,
        zoho_books_invoice_id=row.zoho_books_invoice_id,
        zoho_invoice_number=row.zoho_invoice_number,
        zoho_sync_status=row.zoho_sync_status,
        zoho_credit_note_id=row.zoho_credit_note_id,
        zoho_credit_note_number=row.zoho_credit_note_number,
    )


@router.post("/bills/shipping-payment/{payment_id}", response_model=ZohoBillPushResponse)
def push_shipping_payment_bill(
    payment_id: int,
    background_tasks: BackgroundTasks,
    force: bool = False,
    db: Session = Depends(get_db),
    _user: User = Depends(_require_user),
):
    _require_payables_enabled()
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
    _require_payables_enabled()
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
    _require_payables_enabled()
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
    _require_payables_enabled()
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
    _require_payables_enabled()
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
    )"""Zoho Books integration — bill booking from Atlas TMS payables."""

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session
from typing import List, Optional

from backend.config import (
    ZOHO_AUTO_BOOK_BILLS,
    ZOHO_BOOKS_ORG_ID,
    ZOHO_PAYABLES_ENABLED,
    ZOHO_UTR_POLL_INTERVAL_MINUTES,
)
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