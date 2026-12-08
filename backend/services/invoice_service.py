"""Invoice number helpers — canonical number comes from Zoho Books after booking."""

from __future__ import annotations

import re
from typing import Optional

ATLAS_PENDING_PREFIX = "ATLAS-"
_LPE_NUMBER_RE = re.compile(r"^LPE/\d{2}-\d{2}/\d+", re.IGNORECASE)


def atlas_pending_invoice_number(invoice_id: int) -> str:
    """Placeholder stored until Zoho assigns the real invoice number."""
    return f"{ATLAS_PENDING_PREFIX}{invoice_id}"


def is_atlas_pending_invoice_number(number: Optional[str]) -> bool:
    text = (number or "").strip()
    return text.startswith(ATLAS_PENDING_PREFIX)


def is_legacy_lpe_invoice_number(number: Optional[str]) -> bool:
    return bool(_LPE_NUMBER_RE.match((number or "").strip()))


def resolve_display_invoice_number(
    *,
    invoice_number: Optional[str] = None,
    zoho_invoice_number: Optional[str] = None,
) -> Optional[str]:
    """Prefer Zoho number; hide internal ATLAS pending placeholders."""
    zoho = (zoho_invoice_number or "").strip()
    if zoho:
        return zoho
    inv = (invoice_number or "").strip()
    if not inv or is_atlas_pending_invoice_number(inv):
        return None
    return inv


def apply_zoho_books_invoice_number(row, books_number: Optional[str]) -> None:
    """Set TMS invoice_number and zoho_invoice_number from Zoho Books response."""
    num = (books_number or "").strip()
    if not num:
        return
    row.zoho_invoice_number = num
    row.invoice_number = num