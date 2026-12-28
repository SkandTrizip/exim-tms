from fastapi import APIRouter, Depends, HTTPException, status, UploadFile, File
from sqlalchemy.orm import Session, joinedload
from typing import List, Optional
import datetime
import os
import shutil
import uuid
from backend.routers.auth import require_admin, get_current_user
from backend.models.user import User
from backend.database import get_db
from backend.models.client_master import ClientMaster
from backend.models.client_origin import ClientOrigin
from backend.schemas.client_master import ClientMaster as ClientMasterSchema, ClientMasterCreate
from backend.schemas.client_origin import ClientOrigin as ClientOriginSchema, ClientOriginCreate
from pydantic import BaseModel
from backend.services import client_invoicing_service
from backend.config import UPLOAD_DIR
from backend.utils.logger import logger

CLIENT_DOC_MAX_BYTES = 10 * 1024 * 1024
CLIENT_DOC_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png"}


def save_client_master_upload(file: UploadFile, subfolder: str = "client_masters") -> str:
    if not file or not (file.filename or "").strip():
        raise HTTPException(status_code=400, detail="No file selected.")
    ext = os.path.splitext(file.filename)[1].lower()
    if ext not in CLIENT_DOC_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail="Only PDF, JPG, and PNG files are allowed.",
        )
    file.file.seek(0, os.SEEK_END)
    size = file.file.tell()
    file.file.seek(0)
    if size > CLIENT_DOC_MAX_BYTES:
        raise HTTPException(
            status_code=400,
            detail=f"{file.filename} exceeds the 10 MB limit.",
        )
    dest_dir = os.path.join(UPLOAD_DIR, subfolder)
    os.makedirs(dest_dir, exist_ok=True)
    filename = f"{uuid.uuid4().hex}{ext}"
    dest = os.path.join(dest_dir, filename)
    try:
        with open(dest, "wb") as buf:
            shutil.copyfileobj(file.file, buf)
    except OSError as exc:
        logger.exception("Failed to save client master document: %s", exc)
        raise HTTPException(status_code=500, detail="Could not save the document. Try again.")
    return f"/uploads/{subfolder}/{filename}"

router = APIRouter()


@router.get("/lookup")
def lookup_clients(
    q: Optional[str] = None,
    limit: int = 25,
    db: Session = Depends(get_db),
):
    """
    Search clients by name for dashboard filters (masters + enquiry history).
    """
    from backend.models.enquiry import Enquiry

    term = (q or "").strip()
    cap = max(1, min(int(limit or 25), 50))
    seen: set[str] = set()
    names: List[str] = []

    def add_name(raw: Optional[str]) -> None:
        text = (raw or "").strip()
        if not text:
            return
        key = text.casefold()
        if key in seen:
            return
        seen.add(key)
        names.append(text)

    try:
        master_q = db.query(ClientMaster.client_name).filter(ClientMaster.client_name.isnot(None))
        if term:
            master_q = master_q.filter(ClientMaster.client_name.ilike(f"%{term}%"))
        for (client_name,) in master_q.order_by(ClientMaster.client_name).limit(cap * 4).all():
            add_name(client_name)
            if len(names) >= cap:
                break

        if len(names) < cap:
            enquiry_q = db.query(Enquiry.client_name).filter(
                Enquiry.is_void.is_(False),
                Enquiry.client_name.isnot(None),
            )
            if term:
                enquiry_q = enquiry_q.filter(Enquiry.client_name.ilike(f"%{term}%"))
            for (client_name,) in enquiry_q.order_by(Enquiry.client_name).limit(cap * 4).all():
                add_name(client_name)
                if len(names) >= cap:
                    break

        names.sort(key=lambda s: s.casefold())
        return {
            "success": True,
            "data": {
                "clients": [{"client_name": n} for n in names[:cap]],
            },
        }
    except Exception as exc:
        logger.exception("Client lookup failed: %s", exc)
        db.rollback()
        return {
            "success": False,
            "data": {"clients": []},
            "error": "Could not load clients",
        }


class EnquiryInvoicingTypesRequest(BaseModel):
    enquiry_ids: List[int]

# ── List endpoints ─────────────────────────────────────────────────────────────

@router.get("/origins", response_model=List[ClientOriginSchema])
def get_all_origins(db: Session = Depends(get_db)):
    return db.query(ClientOrigin).all()

@router.get("/masters")
def get_all_client_masters(db: Session = Depends(get_db)):
    from backend.utils.client_utils import strip_branch_suffix
    """
    Returns all masters joined with their origin so the frontend can build
    CompanyName_Main / CompanyName_City labels without extra API calls.
    """
    masters = (
        db.query(ClientMaster)
        .options(joinedload(ClientMaster.origin))
        .all()
    )

    # For each origin, the branch with the smallest id is treated as "main"
    from collections import defaultdict
    origin_min_id: dict = defaultdict(lambda: float('inf'))
    for m in masters:
        if m.origin_id and m.id < origin_min_id[m.origin_id]:
            origin_min_id[m.origin_id] = m.id

    result = []
    for m in masters:
        origin = m.origin
        base_name = origin.unique_client_name if origin else m.client_name
        is_main = (m.id == origin_min_id.get(m.origin_id))
        d = {
            "id": m.id,
            "origin_id": m.origin_id,
            "client_code": m.client_code,
            "client_name": m.client_name,
            "unique_client_name": base_name,
            "is_main": is_main,
            "office_location": m.office_location,
            "office_address": m.office_address,
            "gst_name": m.gst_name,
            "gst_no": m.gst_no,
            "pan_no": m.pan_no,
            "iec_code": m.iec_code,
            "gst_doc_path": m.gst_doc_path,
            "pan_doc_path": m.pan_doc_path,
            "iec_doc_path": m.iec_doc_path,
            "contact_person": m.contact_person,
            "contact_no": m.contact_no,
            "email_id": m.email_id,
            "sales_branch": m.sales_branch,
            "sales_person": m.sales_person,
            "cs_name": m.cs_name,
            "credit_period": m.credit_period,
            "credit_amount": m.credit_amount,
            "payment_terms": m.payment_terms,
            "status": m.status,
            "zoho_customer_id": m.zoho_customer_id,
            "zoho_client_code": m.zoho_client_code,
        }
        result.append(d)
    return result

# ── Create endpoints ───────────────────────────────────────────────────────────

@router.post("/origins", status_code=status.HTTP_201_CREATED)
def create_client_origin(data: ClientOriginCreate, db: Session = Depends(get_db)):
    existing = db.query(ClientOrigin).filter(
        ClientOrigin.unique_client_name == data.unique_client_name
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="A client origin with this name already exists")

    # Save Client Origin
    origin = ClientOrigin(**data.dict(exclude_none=True))
    db.add(origin)
    db.flush()  # get origin.id before commit

    # Auto-generate a client_code for the main branch
    # e.g. "Tata Motors Ltd" → "TATAMOT-MAIN", fallback to "CLIENT-<id>-MAIN"
    name_parts = (data.unique_client_name or "").upper().split()
    abbr = "".join(p[:3] for p in name_parts[:3]).replace(" ", "")[:8]
    base_code = f"{abbr}-MAIN" if abbr else f"CLIENT-{origin.id}-MAIN"

    # Ensure uniqueness
    code_candidate = base_code
    suffix = 1
    while db.query(ClientMaster).filter(ClientMaster.client_code == code_candidate).first():
        code_candidate = f"{base_code}-{suffix}"
        suffix += 1

    # Create ClientMaster as the Main Branch, copying all shared fields
    main_branch = ClientMaster(
        origin_id=origin.id,
        client_code=code_candidate,
        client_name=data.unique_client_name,
        gst_name=data.unique_client_name,
        gst_no=data.gst_no,
        office_location=data.office_location,
        office_address=data.office_address,
        country=data.country,
        pin_code=data.pin_code,
        contact_person=data.contact_person,
        contact_no=data.contact_no,
        email_id=data.email_id,
        contact_person_logistics=data.contact_person_logistics,
        contact_no_logistics=data.contact_no_logistics,
        email_id_logistics=data.email_id_logistics,
        contact_person_finance=data.contact_person_finance,
        contact_no_finance=data.contact_no_finance,
        email_id_finance=data.email_id_finance,
        sales_branch=data.sales_branch,
        sales_person=data.sales_person,
        cs_name=data.cs_name,
        created_by="System (Auto – Main Branch)",
    )
    db.add(main_branch)
    db.commit()
    db.refresh(origin)
    db.refresh(main_branch)

    return {
        "origin": origin,
        "main_branch": main_branch,
        "message": f"Client Origin and Main Branch ('{code_candidate}') created successfully."
    }

@router.post("/masters", response_model=ClientMasterSchema, status_code=status.HTTP_201_CREATED)
def create_client_master(data: ClientMasterCreate, db: Session = Depends(get_db)):
    existing = db.query(ClientMaster).filter(
        ClientMaster.client_code == data.client_code
    ).first()
    if existing:
        raise HTTPException(status_code=400, detail="A client with this client code already exists")
    payload = data.dict(exclude_none=True)
    payload.pop("gst_doc_path", None)
    payload.pop("pan_doc_path", None)
    payload.pop("iec_doc_path", None)
    master = ClientMaster(**payload)
    db.add(master)
    db.commit()
    db.refresh(master)
    return master

@router.patch("/masters/{id}", response_model=ClientMasterSchema)
def update_client_master(id: int, data: ClientMasterCreate, db: Session = Depends(get_db)):
    # Note using ClientMasterCreate for partial update or ClientMasterUpdate if available
    master = db.query(ClientMaster).filter(ClientMaster.id == id).first()
    if not master:
        raise HTTPException(status_code=404, detail="Client Master not found")
        
    update_data = data.dict(exclude_unset=True)
    update_data.pop("gst_doc_path", None)
    update_data.pop("pan_doc_path", None)
    update_data.pop("iec_doc_path", None)
    for key, value in update_data.items():
        setattr(master, key, value)
        
    db.commit()
    db.refresh(master)
    return master

# ── Detail / relation endpoints ───────────────────────────────────────────────

@router.post("/masters/{id}/upload-docs", response_model=ClientMasterSchema)
def upload_client_master_docs(
    id: int,
    gst_doc: Optional[UploadFile] = File(None),
    pan_doc: Optional[UploadFile] = File(None),
    iec_doc: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
):
    """Upload GST, PAN, and IEC documents (10 MB each)."""
    master = db.query(ClientMaster).filter(ClientMaster.id == id).first()
    if not master:
        raise HTTPException(status_code=404, detail="Client Master not found")

    if gst_doc and gst_doc.filename:
        master.gst_doc_path = save_client_master_upload(gst_doc)
    if pan_doc and pan_doc.filename:
        master.pan_doc_path = save_client_master_upload(pan_doc)
    if iec_doc and iec_doc.filename:
        master.iec_doc_path = save_client_master_upload(iec_doc)

    db.commit()
    db.refresh(master)
    return master


@router.get("/masters/by-origin/{origin_id}", response_model=List[ClientMasterSchema])
def get_masters_by_origin(origin_id: int, db: Session = Depends(get_db)):
    return db.query(ClientMaster).filter(ClientMaster.origin_id == origin_id).all()

@router.post("/invoicing-types-by-enquiry")
def invoicing_types_by_enquiry(
    body: EnquiryInvoicingTypesRequest,
    db: Session = Depends(get_db),
):
    """Map enquiry_id → customer_invoicing_type (standard | dual_usd_inr)."""
    return client_invoicing_service.get_customer_invoicing_types_for_enquiries(
        db, body.enquiry_ids or []
    )


@router.get("/master/by-enquiry/{enquiry_id}")
def get_client_details_for_enquiry(enquiry_id: int, db: Session = Depends(get_db)):
    from backend.models.enquiry import Enquiry
    from backend.utils.client_utils import strip_branch_suffix
    enquiry = db.query(Enquiry).filter(Enquiry.id == enquiry_id).first()
    if not enquiry:
        raise HTTPException(status_code=404, detail="Enquiry not found")

    # Strip the branch suffix ("Acme_Mumbai" → "Acme") before looking up the origin
    base_name = strip_branch_suffix(enquiry.client_name)

    origin = db.query(ClientOrigin).filter(
        ClientOrigin.unique_client_name == base_name
    ).first()

    if not origin:
        # Fallback: try matching by branch client_name directly
        master = db.query(ClientMaster).filter(
            ClientMaster.client_name == enquiry.client_name
        ).first()
        if master:
            origin = db.query(ClientOrigin).filter(ClientOrigin.id == master.origin_id).first()
        else:
            return {"error": f"No client origin or master found matching '{enquiry.client_name}'"}
    
    # Find the specific branch matching the stored client_name (for branch-specific details)
    # First try exact match, then fallback to first branch of origin
    master = db.query(ClientMaster).filter(
        ClientMaster.origin_id == origin.id,
        ClientMaster.client_name == enquiry.client_name
    ).first()
    if not master:
        master = db.query(ClientMaster).filter(ClientMaster.origin_id == origin.id).first()

    if not master:
        return {"error": "Client master (branch) not found for this origin"}

    return {"master": master, "origin": origin}

@router.get("/origin/{id}", response_model=ClientOriginSchema)
def get_client_origin(id: int, db: Session = Depends(get_db)):
    origin = db.query(ClientOrigin).filter(ClientOrigin.id == id).first()
    if not origin:
        raise HTTPException(status_code=404, detail="Client Origin not found")
    return origin

@router.get("/master/{id}", response_model=ClientMasterSchema)
def get_client_master(id: int, db: Session = Depends(get_db)):
    master = db.query(ClientMaster).filter(ClientMaster.id == id).first()
    if not master:
        raise HTTPException(status_code=404, detail="Client Master not found")
    return master

@router.patch("/master/{id}/verify", response_model=ClientMasterSchema)
def verify_client_master(
    id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    master = db.query(ClientMaster).filter(ClientMaster.id == id).first()
    if not master:
        raise HTTPException(status_code=404, detail="Client Master not found")
    if master.status == "verified":
        raise HTTPException(status_code=400, detail="Already verified")

    master.status = "verified"
    master.verified_by = admin.username
    master.verified_at = datetime.datetime.utcnow()
    db.commit()
    db.refresh(master)
    return master

@router.patch("/master/{id}/reject", response_model=ClientMasterSchema)
def reject_client_master(
    id: int,
    db: Session = Depends(get_db),
    admin: User = Depends(require_admin)
):
    master = db.query(ClientMaster).filter(ClientMaster.id == id).first()
    if not master:
        raise HTTPException(status_code=404, detail="Client Master not found")
    
    master.status = "rejected"
    master.verified_by = admin.username
    master.verified_at = datetime.datetime.utcnow()
    db.commit()
    db.refresh(master)
    return master
