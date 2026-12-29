# Configuration constants for both Backend and Frontend

import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_AZURE_UPLOAD_DIR = "/home/azureuser/uploads/"


def _default_upload_dir() -> str:
    """Use env, then the Azure host path if it exists, else repo-local uploads/."""
    env = (os.getenv("UPLOAD_DIR") or "").strip()
    if env:
        return env
    if os.path.isdir("/home/azureuser") or os.path.isdir(_AZURE_UPLOAD_DIR):
        return _AZURE_UPLOAD_DIR
    return str(_PROJECT_ROOT / "uploads")


# Azure production usually sets UPLOAD_DIR. Local Mac/Linux uses <repo>/uploads.
UPLOAD_DIR = _default_upload_dir()

# Injected into /js/config.js as CONFIG.API_URL. Use '' so the browser calls /api on the same host
# you opened (localhost, 127.0.0.1, or a public IP). A fixed remote URL breaks local dev (Failed to fetch).
API_URL = os.getenv("API_URL", "")

GOOGLE_MAPS_API_KEY = os.getenv("GOOGLE_MAPS_API_KEY", "")

# Signs login tokens. Set SECRET_KEY in .env: the fallback is in the repo, so anyone
# with the code could forge a login. Changing it signs everyone out once.
_DEFAULT_SECRET_KEY = "exim_tms_secret_key_change_in_production"
SECRET_KEY = (os.getenv("SECRET_KEY") or "").strip() or _DEFAULT_SECRET_KEY
SECRET_KEY_IS_DEFAULT = SECRET_KEY == _DEFAULT_SECRET_KEY

# Comma-separated sites allowed to call the API from a browser.
# The TMS UI is same-origin (/api), so prod does not need CORS. Default is
# localhost only — never "*". Set CORS_ALLOWED_ORIGINS if the API is on another host.
_DEFAULT_CORS_ORIGINS = ",".join((
    "http://localhost",
    "http://localhost:8000",
    "http://localhost:5050",
    "http://127.0.0.1",
    "http://127.0.0.1:8000",
    "http://127.0.0.1:5050",
))
CORS_ALLOWED_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in (os.getenv("CORS_ALLOWED_ORIGINS") or _DEFAULT_CORS_ORIGINS).split(",")
    if origin.strip()
]

# Shared HTML → PDF API (WeasyPrint). Set PDF_API_KEY in .env for external callers.
PDF_API_KEY = os.getenv("PDF_API_KEY", "")
PDF_MAX_HTML_BYTES = int(os.getenv("PDF_MAX_HTML_BYTES", str(1000 * 1024)))  # 1000 KB
# Database (used by backend/database.py)
POSTGRES_USER = os.getenv("POSTGRES_USER", "tmsbackend")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "sharkship@5")
POSTGRES_DB = os.getenv("POSTGRES_DB", "exim_prod")
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "generalagent.postgres.database.azure.com")
POSTGRES_PORT = os.getenv("POSTGRES_PORT", "5432")
EXCHANGE_RATE_API_KEY = os.getenv("EXCHANGE_RATE_API_KEY", "602d23926fb209dcce76d258")

# Zoho Books (India datacenter defaults; override for .com / .eu if needed)
ZOHO_CLIENT_ID = (os.getenv("ZOHO_CLIENT_ID") or "").strip()
ZOHO_CLIENT_SECRET = (os.getenv("ZOHO_CLIENT_SECRET") or "").strip()
ZOHO_REFRESH_TOKEN = (os.getenv("ZOHO_REFRESH_TOKEN") or "").strip()
ZOHO_BOOKS_ORG_ID = (os.getenv("ZOHO_BOOKS_ORG_ID") or "").strip()
ZOHO_ACCOUNTS_URL = (os.getenv("ZOHO_ACCOUNTS_URL") or "https://accounts.zoho.in").strip()
ZOHO_API_BASE = (os.getenv("ZOHO_API_BASE") or "https://www.zohoapis.in/books/v3").strip()
# Payables (shipping / overhead → Zoho Bills). Off by default; set ZOHO_PAYABLES_ENABLED=true to turn on.
ZOHO_PAYABLES_ENABLED = (os.getenv("ZOHO_PAYABLES_ENABLED") or "").strip().lower() in (
    "1",
    "true",
    "yes",
)
# Receivables (client invoices → Zoho Invoices). On by default when OAuth is set.
ZOHO_RECEIVABLES_ENABLED = (os.getenv("ZOHO_RECEIVABLES_ENABLED") or "true").strip().lower() in (
    "1",
    "true",
    "yes",
)
ZOHO_AUTO_BOOK_INVOICES = (os.getenv("ZOHO_AUTO_BOOK_INVOICES") or "true").strip().lower() in (
    "1",
    "true",
    "yes",
)
ZOHO_AUTO_BOOK_BILLS = (os.getenv("ZOHO_AUTO_BOOK_BILLS") or "").strip().lower() in (
    "1",
    "true",
    "yes",
)
# Optional Zoho Invoice custom field id for LR (default: LR goes on invoice reference_number only)
ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID = (os.getenv("ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID") or "").strip()
ZOHO_INVOICE_LR_NO_FIELD_LABEL = (os.getenv("ZOHO_INVOICE_LR_NO_FIELD_LABEL") or "LR No.").strip()
# Zoho Books transaction number series for customer invoices (not Default Transaction Series)
ZOHO_INVOICE_AUTONUMBER_GROUP_ID = (os.getenv("ZOHO_INVOICE_AUTONUMBER_GROUP_ID") or "").strip()
ZOHO_INVOICE_TRANSACTION_SERIES_NAME = (
    os.getenv("ZOHO_INVOICE_TRANSACTION_SERIES_NAME") or "Exim"
).strip()
_zoho_utr_poll = (os.getenv("ZOHO_UTR_POLL_INTERVAL_MINUTES") or "").strip()
try:
    ZOHO_UTR_POLL_INTERVAL_MINUTES = max(0, int(_zoho_utr_poll)) if _zoho_utr_poll else 0
except ValueError:
    ZOHO_UTR_POLL_INTERVAL_MINUTES = 0

# POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
# POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "Skand0822%40")
# POSTGRES_DB = os.getenv("POSTGRES_DB", "exim_local")
# POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
# POSTGRES_PORT = os.getenv("POSTGRES_PORT", "5432")
# EXCHANGE_RATE_API_KEY = os.getenv("EXCHANGE_RATE_API_KEY", "602d23926fb209dcce76d258")

# SQLAlchemy pool tuning (override via env if needed)
DB_POOL_SIZE = int(os.getenv("DB_POOL_SIZE", "10"))
DB_MAX_OVERFLOW = int(os.getenv("DB_MAX_OVERFLOW", "20"))
DB_POOL_TIMEOUT = int(os.getenv("DB_POOL_TIMEOUT", "30"))
DB_POOL_RECYCLE = int(os.getenv("DB_POOL_RECYCLE", "600"))

AUTH_USERS = [
    {"username": "Rohit", "full_name": "Rohit", "password": "rohit@3145", "is_admin": True},
    {"username": "admin", "full_name": "Rohit", "password": "logipod@488!", "is_admin": True},
    {"username": "Sachin", "full_name": "Sachin ", "password": "sachin@5789!#$", "is_admin": False},
    {"username": "Shokin", "full_name":"Shokin Saifi","password": "shokin@2538!#", "is_admin": False},
    {"username": "Operations", "full_name":"Dapen","password": "ops@4567!#", "is_admin": False},
    {"username": "ashok.jangra@logipod.in", "full_name":"Ashok","password": "ashok@4567!#", "is_admin": False},
    {"username": "satkar.grewal@logipod.in", "full_name":"Satkar","password": "exim@4532!#", "is_admin": False},
    {"username": "madan.rajput@logipod.in", "full_name":"Madan","password": "madan@4568!#", "is_admin": False},
    {"username": "ca@logipod.in", "full_name":"Shobhit","password": "ca@4569!#", "is_admin": False},
    {"username": "Sales", "full_name":"Sales","password": "sales@4567!#", "is_admin": False},
    {"username": "ashish@logipod.in", "full_name":"Ashish","password": "Ashish@4567!#", "is_admin": False},
    {"username": "Nihal", "full_name": "Nihal Singh", "password": "nihal@4571!#", "is_admin": False, "role": "invoice_booker"},
    {"username": "Ajeet", "full_name": "Ajeet", "password": "ajeet@4572!#", "is_admin": False, "role": "invoice_booker"},
    {"username": "Chandrashekhar", "full_name": "Chandrashekhar", "password": "chandrashekhar@4573!#", "is_admin": False, "role": "invoice_booker"},

]

# Admin usernames (case-insensitive check is done in code)
ADMIN_USERS = [u["username"].lower() for u in AUTH_USERS if u.get("is_admin")]

# Finance: Create Invoice + Zoho booking only (limited nav in the app shell)
INVOICE_BOOKER_USERS = [
    u["username"].lower()
    for u in AUTH_USERS
    if (u.get("role") or "").strip().lower() == "invoice_booker"
]

# May approve shipping-line vendor invoice → unlocks Finance → Create Invoice
FINANCE_INVOICE_APPROVER_USERS = list(
    dict.fromkeys(
        ADMIN_USERS + [u["username"].lower() for u in AUTH_USERS if u["username"].lower() == "operations"]
    )
)

CONTAINER_TYPES = [
    "20'STD", "40'STD", "40'HC", "45'HC",
    "20'FR(In-guage)", "40'FR(In-guage)",
    "20'FR(Out-guage)", "40'FR(Out-guage)",
    "20'OT(In-guage)", "40'OT(In-guage)",
    "20'OT(Out-guage)", "40'OT(Out-guage)",
    "20'Reefer", "40'Reefer"
]

AIR_PACKAGE_TYPES = [
    "Carton", "Pallet", "Crate", "Box", "Bag",
    "Bundle", "Drum", "Case", "Wooden Box", "Skid", "Loose"
]

SHIPMENT_TYPES = ["FCL (Full Container Load)", "LCL (Less Container Load)", "Air Freight"]
CLIENTS = [] # Now fetched from CLIENT MASTER (Database)
SCOPES = ["Port to Port", "Port to Door", "Door to Port", "Door to Door"]
MODES = ["Rail - Line Scope", "Road - Logipod Scope", "Rail - Client Scope", "Road - Client Scope"]
INCOTERMS = [
    "EXW - Ex Works", "CIF - Cost, Insurance & Freight", "CFR - Cost & Freight", 
    "DAP - Delivered at Place", "DDP - Delivered Duty Paid", "FOB - Free on Board"
]
SHIPPING_LINES = ["Maersk", "MSC", "CMA CGM", "Hapag-Lloyd", "ONE", "Evergreen", "HMM", "Yang Ming", "ZIM", "Wan Hai"]

DEFAULT_CHARGES = [
    { "desc": "Ocean Freight", "account": "On Your Account", "curr": "USD", "on": "Per Container", "hsn_sac": "996521" },
    { "desc": "BL Fee", "account": "On Your Account", "curr": "INR", "on": "Per BL", "hsn_sac": "996799" },
    { "desc": "Origin THC", "account": "On Your Account", "curr": "INR", "on": "Per Container", "hsn_sac": "996711" },
    { "desc": "Seal Charge", "account": "On Your Account", "curr": "INR", "on": "Per Container", "hsn_sac": "996799" },
]

# Prefilled pricing lines when shipment type is Air Freight (HSN/SAC for invoicing reference).
AIR_DEFAULT_CHARGES = [
    { "desc": "AIR FREIGHT", "account": "On Your Account", "curr": "USD", "on": "Per Container", "hsn_sac": "996531" },
    { "desc": "AMS FEE", "account": "On Your Account", "curr": "USD", "on": "Per BL", "hsn_sac": "996713" },
    { "desc": "AWB FEES+TEDI+PCA", "account": "On Your Account", "curr": "INR", "on": "Per BL", "hsn_sac": "996713" },
    { "desc": "ASI", "account": "On Your Account", "curr": "INR", "on": "Per BL", "hsn_sac": "996713" },
    { "desc": "CGC", "account": "On Your Account", "curr": "INR", "on": "Per BL", "hsn_sac": "996713" },
    { "desc": "LABELLING FEE", "account": "On Your Account", "curr": "INR", "on": "Per BL", "hsn_sac": "996713" },
    { "desc": "CUSTOM CLEARANCE FEE - ORIGIN", "account": "On Your Account", "curr": "INR", "on": "Per BL", "hsn_sac": "996713" },
    { "desc": "TERMINAL HANDLING CHARGES - ORIGIN", "account": "On Your Account", "curr": "INR", "on": "Per Container", "hsn_sac": "996719" },
]

# Currencies offered on charge line items; INR is always settlement currency (rate 1).
CHARGE_CURRENCIES = ["USD", "EUR", "GBP", "JPY", "INR"]

# Customer invoicing: how many / which currency client invoices are raised in.
CUSTOMER_INVOICING_STANDARD = "standard"
CUSTOMER_INVOICING_DUAL_USD_INR = "dual_usd_inr"
CUSTOMER_INVOICING_TYPES = {
    CUSTOMER_INVOICING_STANDARD: "Standard (single invoice, INR presentation)",
    CUSTOMER_INVOICING_DUAL_USD_INR: "Dual — USD charges invoice + INR charges invoice",
}

def _invoice_bank_accounts_for_frontend() -> dict:
    from backend.utils.invoice_bank import INVOICE_BANK_ACCOUNTS

    return INVOICE_BANK_ACCOUNTS


def get_frontend_config() -> dict:
    return {
        "containerTypes": CONTAINER_TYPES,
        "airPackageTypes": AIR_PACKAGE_TYPES,
        "shipmentTypes": SHIPMENT_TYPES,
        "clients": CLIENTS,
        "scopes": SCOPES,
        "modes": MODES,
        "incoterms": INCOTERMS,
        "shippingLines": SHIPPING_LINES,
        "defaultCharges": DEFAULT_CHARGES,
        "airDefaultCharges": AIR_DEFAULT_CHARGES,
        "CHARGE_CURRENCIES": CHARGE_CURRENCIES,
        "customerInvoicingTypes": CUSTOMER_INVOICING_TYPES,
        "invoiceBankAccounts": _invoice_bank_accounts_for_frontend(),
    }


def build_database_url() -> str:
    """Build a PostgreSQL URL with a URL-encoded password."""
    from urllib.parse import quote_plus

    encoded_password = quote_plus(POSTGRES_PASSWORD)
    return (
        f"postgresql://{POSTGRES_USER}:{encoded_password}"
        f"@{POSTGRES_HOST}:{POSTGRES_PORT}/{POSTGRES_DB}"
    )
