"""Low-level Zoho Books REST client."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

import requests

from backend.config import ZOHO_API_BASE, ZOHO_BOOKS_ORG_ID
from backend.services.zoho_token_service import get_zoho_access_token
from backend.utils.logger import logger


class ZohoBooksError(Exception):
    def __init__(self, message: str, *, status_code: Optional[int] = None, payload: Any = None):
        super().__init__(message)
        self.status_code = status_code
        self.payload = payload


def _org_params(extra: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    if not ZOHO_BOOKS_ORG_ID:
        raise ZohoBooksError("ZOHO_BOOKS_ORG_ID is not set")
    params = {"organization_id": ZOHO_BOOKS_ORG_ID}
    if extra:
        params.update(extra)
    return params


def books_request(
    method: str,
    path: str,
    *,
    json_body: Optional[Dict[str, Any]] = None,
    params: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    token = get_zoho_access_token()
    base = ZOHO_API_BASE.rstrip("/")
    path = path.lstrip("/")
    url = f"{base}/{path}"
    merged = _org_params(params)
    headers = {"Authorization": f"Zoho-oauthtoken {token}"}

    resp = requests.request(
        method.upper(),
        url,
        headers=headers,
        params=merged,
        json=json_body,
        timeout=45,
    )
    try:
        data = resp.json()
    except ValueError:
        data = {"raw": resp.text}

    if resp.status_code not in (200, 201):
        logger.error("Zoho Books %s %s failed: %s", method, path, data)
        message = data.get("message") if isinstance(data, dict) else resp.text
        raise ZohoBooksError(
            message or f"Zoho Books API error ({resp.status_code})",
            status_code=resp.status_code,
            payload=data if isinstance(data, dict) else None,
        )
    if isinstance(data, dict):
        code = data.get("code")
        if code is not None:
            try:
                if int(code) != 0:
                    raise ZohoBooksError(
                        data.get("message") or "Zoho Books returned an error",
                        status_code=resp.status_code,
                        payload=data,
                    )
            except (TypeError, ValueError):
                pass
    return data if isinstance(data, dict) else {}


def search_vendor_contact_id(vendor_name: str) -> Optional[str]:
    """Find a vendor contact id by name (best-effort match)."""
    name = (vendor_name or "").strip()
    if not name:
        return None
    data = books_request(
        "GET",
        "contacts",
        params={
            "contact_type": "vendor",
            "search_text": name,
        },
    )
    contacts: List[Dict[str, Any]] = data.get("contacts") or []
    if not contacts:
        return None
    target = name.lower()
    for c in contacts:
        cn = (c.get("contact_name") or "").strip().lower()
        if cn == target:
            return str(c.get("contact_id"))
    if len(contacts) == 1:
        return str(contacts[0].get("contact_id"))
    for c in contacts:
        cn = (c.get("contact_name") or "").strip().lower()
        if target in cn or cn in target:
            return str(c.get("contact_id"))
    return None


def create_bill(
    *,
    vendor_id: str,
    bill_date: str,
    reference_number: str,
    line_items: List[Dict[str, Any]],
    notes: Optional[str] = None,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "vendor_id": vendor_id,
        "date": bill_date,
        "reference_number": reference_number[:100],
        "line_items": line_items,
    }
    if notes:
        body["notes"] = notes[:1000]
    return books_request("POST", "bills", json_body=body)


def get_bill_payments(bill_id: str) -> Dict[str, Any]:
    """List payments applied to a vendor bill (OAuth: ZohoBooks.bills.READ)."""
    bid = (bill_id or "").strip()
    if not bid:
        raise ZohoBooksError("bill_id is required")
    return books_request("GET", f"bills/{bid}/payments")