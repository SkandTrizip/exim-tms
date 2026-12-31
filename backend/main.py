import sys
import os
import time
from fastapi import Depends, FastAPI, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

# Add the project root to sys.path to resolve 'backend' imports
sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from backend.routers import enquiry, pricing, workflow, port, exchange_rate, quote, tracking, auth, client, dashboard, invoice, finance, shipping_line, google_maps, search, overhead, payee, pdf, zoho
from backend.models.user import User
from backend.models.invoice import Invoice
from backend.models.finance import ShippingPayment, OverheadPayment
from backend.models.overhead import Overhead
from backend.models.payee import Payee
from backend.models.final_quote import FinalQuote, FinalQuoteContainer, FinalQuoteCharge
from backend.models.final_quote_overhead import FinalQuoteOverhead
from backend.models.enquiry_economics import EnquiryEconomics
from backend.config import (
    get_frontend_config,
    UPLOAD_DIR,
    API_URL,
    ADMIN_USERS,
    INVOICE_BOOKER_USERS,
    CORS_ALLOWED_ORIGINS,
    SECRET_KEY_IS_DEFAULT,
)
from backend.routers.auth import WRITE_METHODS, require_login_for_writes
from backend.utils.logger import logger
import json

from backend.database import engine, Base
from sqlalchemy import text, inspect
from sqlalchemy.exc import ProgrammingError

# Create database tables
Base.metadata.create_all(bind=engine)

# Auto-add new columns to existing tables when they don't exist yet
_column_migrations = [
    ("enquiries", "hbl_required", "BOOLEAN DEFAULT false"),
    ("enquiries", "delivery_agent", "TEXT"),
    ("enquiries", "vessel", "VARCHAR"),
    ("enquiries", "voyage_no", "VARCHAR"),
    ("enquiries", "notify_party_address", "TEXT"),
    ("enquiries", "notify_party_2_address", "TEXT"),
    ("enquiries", "hbl_document_snapshot", "TEXT"),
    ("enquiries", "hbl_document_saved_at", "TIMESTAMP"),
    ("enquiries", "air_cargo_details", "TEXT"),
    ("enquiries", "client_master_id", "INTEGER"),
    ("shipment_statuses", "container_number", "VARCHAR"),
    ("shipment_statuses", "booking_cancelled_at", "TIMESTAMP"),
    ("shipment_statuses", "shipping_invoice_approved_at", "TIMESTAMP"),
    ("shipment_statuses", "shipping_invoice_approved_by", "VARCHAR"),
    ("invoices", "customer_invoice_no", "VARCHAR"),
    ("invoices", "item_type", "VARCHAR DEFAULT 'all'"),
    ("invoices", "remark", "TEXT"),
    ("invoices", "additional_doc_id", "INTEGER"),
    ("invoices", "currency_mode", "VARCHAR"),
    ("invoices", "bank_account", "VARCHAR"),
    ("invoices", "usd_roe", "FLOAT"),
    ("invoices", "zoho_invoice_number", "VARCHAR"),
    ("invoices", "zoho_invoice_date", "DATE"),
    ("invoices", "zoho_books_invoice_id", "VARCHAR"),
    ("invoices", "zoho_sync_status", "VARCHAR"),
    ("invoices", "zoho_sync_error", "VARCHAR"),
    ("invoices", "zoho_synced_at", "TIMESTAMP"),
    ("invoices", "zoho_credit_note_id", "VARCHAR"),
    ("invoices", "zoho_credit_note_number", "VARCHAR"),
    ("client_master", "customer_invoicing_type", "VARCHAR DEFAULT 'standard'"),
    ("client_master", "zoho_customer_id", "VARCHAR"),
    ("client_master", "zoho_client_code", "VARCHAR"),
    ("client_master", "gst_applicable", "BOOLEAN DEFAULT true"),
    ("client_master", "gst_doc_path", "VARCHAR"),
    ("client_master", "pan_doc_path", "VARCHAR"),
    ("client_master", "iec_doc_path", "VARCHAR"),
    ("quotes", "initial_quote_snapshot", "TEXT"),
    ("quotes", "final_quote_snapshot", "TEXT"),
    ("quotes", "accepted_remarks_reason", "VARCHAR"),
    ("quotes", "accepted_remarks_other", "TEXT"),
    ("final_quotes", "revision_remarks_reason", "VARCHAR"),
    ("final_quotes", "revision_remarks_other", "TEXT"),
    ("quote_charges", "vendor_exchange_rate", "FLOAT DEFAULT 1.0"),
    ("final_quote_charges", "vendor_exchange_rate", "FLOAT DEFAULT 1.0"),
    ("quote_charges", "hsn_sac", "VARCHAR"),
    ("final_quote_charges", "hsn_sac", "VARCHAR"),
    ("enquiry_economics", "sob_date", "DATE"),
    ("enquiry_economics", "si_date", "DATE"),
    ("overhead_payments", "pay_to_type", "VARCHAR DEFAULT 'payee'"),
    ("overhead_payments", "cost_impact", "VARCHAR DEFAULT 'add_to_shipping_line'"),
    ("final_quote_overheads", "pay_to_type", "VARCHAR DEFAULT 'payee'"),
    ("final_quote_overheads", "payee_id", "INTEGER"),
    ("final_quote_overheads", "payee_name", "VARCHAR"),
    ("shipping_payments", "vendor_bill_number", "VARCHAR"),
    ("shipping_payments", "zoho_bill_id", "VARCHAR"),
    ("shipping_payments", "zoho_bill_number", "VARCHAR"),
    ("shipping_payments", "zoho_sync_status", "VARCHAR"),
    ("shipping_payments", "zoho_sync_error", "VARCHAR"),
    ("shipping_payments", "zoho_synced_at", "TIMESTAMP"),
    ("shipping_payments", "zoho_utr_synced_at", "TIMESTAMP"),
    ("overhead_payments", "zoho_bill_id", "VARCHAR"),
    ("overhead_payments", "zoho_bill_number", "VARCHAR"),
    ("overhead_payments", "zoho_sync_status", "VARCHAR"),
    ("overhead_payments", "zoho_sync_error", "VARCHAR"),
    ("overhead_payments", "zoho_synced_at", "TIMESTAMP"),
    ("overhead_payments", "zoho_utr_synced_at", "TIMESTAMP"),
    ("payees", "zoho_vendor_id", "VARCHAR"),
    ("shipping_lines", "tds_percent", "FLOAT DEFAULT 2.0"),
]
with engine.connect() as _conn:
    _inspector = inspect(engine)
    for _table, _col, _col_type in _column_migrations:
        existing = [c["name"] for c in _inspector.get_columns(_table)]
        if _col not in existing:
            try:
                _conn.execute(text(f'ALTER TABLE {_table} ADD COLUMN {_col} {_col_type}'))
                logger.info(f"Added column {_table}.{_col}")
            except ProgrammingError:
                # If multiple workers start at once, or the inspector is stale,
                # the column may already exist; don't crash the app.
                logger.info(f"Column already exists (race): {_table}.{_col}")
    _conn.commit()

_index_migrations = [
    ("quotes", "idx_quotes_status", "status"),
    ("quotes", "idx_quotes_enquiry_id", "enquiry_id"),
    ("shipment_statuses", "idx_shipment_statuses_enquiry_id", "enquiry_id"),
    ("invoices", "idx_invoices_payment_due_date", "payment_due_date"),
    ("invoices", "idx_invoices_is_paid", "is_paid"),
]
with engine.connect() as _conn:
    for _table, _index_name, _column in _index_migrations:
        try:
            _conn.execute(
                text(f'CREATE INDEX IF NOT EXISTS {_index_name} ON {_table} ("{_column}")')
            )
            logger.info(f"Ensured index {_index_name} on {_table}.{_column}")
        except ProgrammingError:
            logger.info(f"Index already exists or skipped: {_index_name}")
    _conn.commit()

# Allow duplicate overhead names (drop legacy unique constraint/index if present)
with engine.connect() as _conn:
    try:
        _conn.execute(text("ALTER TABLE overheads DROP CONSTRAINT IF EXISTS overheads_overhead_name_key"))
        logger.info("Dropped unique constraint overheads_overhead_name_key (if present)")
    except ProgrammingError:
        logger.info("Unique constraint overheads_overhead_name_key already absent or skipped")
    try:
        _conn.execute(text("DROP INDEX IF EXISTS ix_overheads_overhead_name"))
        _conn.execute(
            text("CREATE INDEX IF NOT EXISTS ix_overheads_overhead_name ON overheads (overhead_name)")
        )
        logger.info("Ensured non-unique index ix_overheads_overhead_name on overheads.overhead_name")
    except ProgrammingError:
        logger.info("Overheads overhead_name index migration skipped")
    _conn.commit()

# Payment received = payment_date set (UTR/reference optional)
with engine.connect() as _conn:
    try:
        _conn.execute(
            text(
                "UPDATE invoices SET is_paid = true "
                "WHERE payment_date IS NOT NULL AND COALESCE(is_paid, false) = false"
            )
        )
        _conn.commit()
        logger.info("Synced invoices.is_paid from payment_date where needed")
    except ProgrammingError:
        logger.info("Invoice is_paid sync skipped")

# Existing trips: treat vendor shipping invoice as already approved
with engine.connect() as _conn:
    try:
        _conn.execute(
            text(
                "UPDATE shipment_statuses SET shipping_invoice_approved_at = shipping_invoice, "
                "shipping_invoice_approved_by = 'legacy' "
                "WHERE shipping_invoice IS NOT NULL AND shipping_invoice_approved_at IS NULL"
            )
        )
        _conn.commit()
        logger.info("Backfilled shipping_invoice_approved_at for existing rows")
    except ProgrammingError:
        logger.info("Shipping invoice approval backfill skipped")

_enable_api_docs = os.getenv("ENABLE_API_DOCS", "").strip().lower() in (
    "1",
    "true",
    "yes",
)
app = FastAPI(
    title="Exim TMS API",
    description="Backend API for Exim Transport Management System",
    version="1.0.0",
    docs_url="/docs" if _enable_api_docs else None,
    redoc_url="/redoc" if _enable_api_docs else None,
    openapi_url="/openapi.json" if _enable_api_docs else None,
    # Covers every route, so a new endpoint cannot be left open by accident.
    dependencies=[Depends(require_login_for_writes)],
)

logger.info("Starting Exim TMS API Application...")
if not _enable_api_docs:
    logger.info("API docs disabled (set ENABLE_API_DOCS=true to expose /docs)")
if SECRET_KEY_IS_DEFAULT:
    logger.warning("SECRET_KEY is not set in .env: login tokens use the key in the repo and can be forged")


@app.on_event("startup")
def _start_zoho_utr_poll():
    from backend.services.zoho_utr_poll import start_zoho_utr_poll_thread

    start_zoho_utr_poll_thread()

# --- Request/Response logging (targeted + safe) ---
def _truncate_bytes(data: bytes, limit: int = 4096) -> bytes:
    if data is None:
        return b""
    if len(data) <= limit:
        return data
    return data[:limit] + b"...<truncated>"

def _is_textual_content_type(content_type: str | None) -> bool:
    if not content_type:
        return False
    ct = content_type.lower()
    return (
        "application/json" in ct
        or "text/" in ct
        or "application/javascript" in ct
        or "application/xml" in ct
        or "application/x-www-form-urlencoded" in ct
    )

def _caller_for_log(request) -> str:
    """Who sent a write. Headers come from the caller, so treat them as a hint, not proof."""
    headers = request.headers
    return "user=%s forwarded_for=%s agent=%r" % (
        getattr(request.state, "username", None) or "-",
        (headers.get("x-forwarded-for") or headers.get("x-real-ip") or "-")[:100],
        (headers.get("user-agent") or "-")[:120],
    )


@app.middleware("http")
async def log_http_traffic(request, call_next):
    start = time.perf_counter()
    path = request.url.path
    method = request.method.upper()
    client = getattr(request, "client", None)
    client_ip = getattr(client, "host", None)
    request.state.username = None

    # Only log request/response bodies for invoice record endpoint
    log_body = (method == "POST" and path == "/api/invoice/record")

    req_body_bytes = b""
    if log_body:
        try:
            req_body_bytes = await request.body()
        except Exception:
            req_body_bytes = b"<unreadable>"

    try:
        response = await call_next(request)
    except Exception:
        elapsed_ms = int((time.perf_counter() - start) * 1000)
        if log_body:
            logger.exception(
                "HTTP %s %s crashed (%sms) client=%s request_body=%s",
                method,
                path,
                elapsed_ms,
                client_ip,
                _truncate_bytes(req_body_bytes).decode("utf-8", errors="replace"),
            )
        else:
            logger.exception("HTTP %s %s crashed (%sms) client=%s", method, path, elapsed_ms, client_ip)
        raise

    # FastAPI/Starlette response is already built; we can wrap the body by iterating it.
    elapsed_ms = int((time.perf_counter() - start) * 1000)
    status = getattr(response, "status_code", None)
    content_type = response.headers.get("content-type")

    if method in WRITE_METHODS:
        client_ip = f"{client_ip} {_caller_for_log(request)}"

    if not log_body:
        logger.info("HTTP %s %s -> %s (%sms) client=%s", method, path, status, elapsed_ms, client_ip)
        return response

    # Capture response body (best effort) for this endpoint only
    try:
        body_chunks: list[bytes] = []
        async for chunk in response.body_iterator:
            body_chunks.append(chunk)
        body = b"".join(body_chunks)
        preview = _truncate_bytes(body).decode("utf-8", errors="replace") if _is_textual_content_type(content_type) else "<non-textual>"

        logger.info(
            "HTTP %s %s -> %s (%sms) client=%s request_body=%s response_body=%s",
            method,
            path,
            status,
            elapsed_ms,
            client_ip,
            _truncate_bytes(req_body_bytes).decode("utf-8", errors="replace"),
            preview,
        )

        return Response(
            content=body,
            status_code=response.status_code,
            headers=dict(response.headers),
            media_type=response.media_type,
        )
    except Exception:
        logger.exception("HTTP %s %s logging failed", method, path)
        return response

# Configure CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ALLOWED_ORIGINS,
    # NOTE: `allow_credentials=True` cannot be used with wildcard origins ("*").
    # Browsers will reject such responses, causing `fetch()` to fail with
    # "TypeError: Failed to fetch" even when the server responds.
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include Routers
app.include_router(enquiry.router, prefix="/api/enquiry", tags=["Enquiry"])
app.include_router(pricing.router, prefix="/api/pricing", tags=["Pricing"])
app.include_router(workflow.router, prefix="/api/workflow", tags=["Workflow"])
app.include_router(port.router, prefix="/api/ports", tags=["Ports"])
app.include_router(exchange_rate.router, prefix="/api/exchange-rate", tags=["Exchange Rate"])
app.include_router(quote.router, prefix="/api", tags=["Quotes"])
app.include_router(tracking.router, prefix="/api", tags=["Tracking"])
app.include_router(auth.router, prefix="/api/auth", tags=["Auth"])
app.include_router(client.router, prefix="/api/client", tags=["Client"])
app.include_router(dashboard.router, prefix="/api/dashboard", tags=["Dashboard"])
app.include_router(invoice.router, prefix="/api", tags=["Invoice"])
app.include_router(finance.router, prefix="/api", tags=["Finance"])
app.include_router(shipping_line.router, prefix="/api/shipping-lines", tags=["Shipping Lines"])
app.include_router(overhead.router, prefix="/api/overheads", tags=["Overheads"])
app.include_router(payee.router, prefix="/api/payees", tags=["Payees"])
app.include_router(google_maps.router, prefix="/api", tags=["Google Maps"])
app.include_router(search.router, prefix="/api", tags=["Global Search"])
app.include_router(pdf.router, prefix="/api", tags=["PDF"])
app.include_router(zoho.router, prefix="/api", tags=["Zoho Books"])

@app.get("/api")
async def root():
    return {"message": "Welcome to Exim TMS API"}

@app.get("/favicon.ico", include_in_schema=False)
async def favicon():
    return Response(status_code=204)

async def debug_routes():
    routes = []
    for route in app.routes:
        routes.append({
            "path": route.path,
            "name": route.name,
            "methods": list(route.methods) if hasattr(route, 'methods') else []
        })
    return routes

# Lists every endpoint, so it is only on when the API docs are.
if _enable_api_docs:
    app.add_api_route("/api/debug-routes", debug_routes, methods=["GET"])

# Serve uploads directory (configured in backend/config.py)
if not os.path.exists(UPLOAD_DIR):
    os.makedirs(UPLOAD_DIR, exist_ok=True)

app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")

_config_js_cache: dict = {"content": None, "expires_at": 0.0}
_CONFIG_JS_TTL_SECONDS = 300
# A stale copy in the browser would miss the sign-in handling in auth-fetch.js.
_CONFIG_JS_HEADERS = {"Cache-Control": "no-cache"}


def _build_config_js() -> str:
    from backend.database import SessionLocal
    from backend.models.client_master import ClientMaster
    from backend.models.shipping_line import ShippingLine

    config_dict = get_frontend_config()
    db = SessionLocal()
    try:
        db_clients = db.query(ClientMaster.client_name).distinct().all()
        if db_clients:
            config_dict["clients"] = [c[0] for c in db_clients if c[0]]

        db_shipping_lines = (
            db.query(ShippingLine.shipping_line_name)
            .filter(ShippingLine.status == "verified")
            .distinct()
            .all()
        )
        if db_shipping_lines:
            config_dict["shippingLines"] = [s[0] for s in db_shipping_lines if s[0]]
    except Exception as e:
        logger.error("Error fetching data for config.js: %s", e)
    finally:
        db.close()

    api_base_js = json.dumps(API_URL if API_URL else "")
    # Shipped with config.js because every page that calls the API already loads it.
    frontend_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")
    auth_fetch_path = os.path.join(frontend_dir, "js", "auth-fetch.js")
    try:
        with open(auth_fetch_path, encoding="utf-8") as f:
            auth_fetch_js = f.read()
    except OSError:
        logger.error("auth-fetch.js missing at %s; serving CONFIG without fetch wrapper", auth_fetch_path)
        auth_fetch_js = ""
    return f"""
const CONFIG = {json.dumps(config_dict)};
window.CONFIG = CONFIG;  // a top-level const is not on window, and the role checks look there
CONFIG.API_URL = {api_base_js};
CONFIG.adminUsers = {json.dumps(ADMIN_USERS)};
CONFIG.invoiceBookerUsers = {json.dumps(INVOICE_BOOKER_USERS)};
{auth_fetch_js}
"""


# Serve dynamic config
@app.get("/js/config.js")
def serve_config_js():
    now = time.time()
    cached = _config_js_cache.get("content")
    if cached and now < _config_js_cache.get("expires_at", 0):
        return Response(content=cached, media_type="application/javascript", headers=_CONFIG_JS_HEADERS)

    try:
        js_content = _build_config_js()
    except Exception:
        logger.exception("config.js failed; serving a same-origin fallback so the UI can load")
        return Response(
            content='const CONFIG = {}; CONFIG.API_URL = "";\n',
            media_type="application/javascript",
            headers=_CONFIG_JS_HEADERS,
        )
    _config_js_cache["content"] = js_content
    _config_js_cache["expires_at"] = now + _CONFIG_JS_TTL_SECONDS
    return Response(content=js_content, media_type="application/javascript", headers=_CONFIG_JS_HEADERS)

# Serve explicit frontend pages without .html
from fastapi import Request
from fastapi.responses import FileResponse

frontend_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "frontend")

@app.get("/login", include_in_schema=False)
@app.get("/enquiry", include_in_schema=False)
@app.get("/pricing", include_in_schema=False)
@app.get("/upload-track", include_in_schema=False)
@app.get("/finance-details", include_in_schema=False)
@app.get("/create-invoice", include_in_schema=False)
@app.get("/generate-hbl", include_in_schema=False)
@app.get("/hbl-document", include_in_schema=False)
@app.get("/client-master", include_in_schema=False)
@app.get("/shipping-line", include_in_schema=False)
@app.get("/overhead-master", include_in_schema=False)
@app.get("/payee-master", include_in_schema=False)
@app.get("/record-payment", include_in_schema=False)
async def serve_frontend_pages(request: Request):
    page = request.url.path.strip("/")
    file_path = os.path.join(frontend_path, f"{page}.html")
    if os.path.exists(file_path):
        return FileResponse(file_path)
    return Response(status_code=404)

app.mount("/", StaticFiles(directory=frontend_path, html=True), name="frontend")

if __name__ == "__main__":
    import uvicorn
    # Use uvicorn.run for the app and enable reload for development
    uvicorn.run("backend.main:app", host="0.0.0.0", port=5050, reload=True)
