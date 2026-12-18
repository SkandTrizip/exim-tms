"""Low-level Zoho Books REST client."""

from __future__ import annotations

import re
from typing import Any, Dict, List, Optional

import requests

from backend.config import (
    ZOHO_API_BASE,
    ZOHO_BOOKS_ORG_ID,
    ZOHO_INVOICE_AUTONUMBER_GROUP_ID,
    ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID,
    ZOHO_INVOICE_LR_NO_FIELD_LABEL,
    ZOHO_INVOICE_TRANSACTION_SERIES_NAME,
)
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


def normalize_gstin(value: Optional[str]) -> str:
    """Normalize GSTIN for comparison (strip whitespace, uppercase)."""
    if not value:
        return ""
    return re.sub(r"\s+", "", str(value).strip()).upper()


def _contact_gstin(contact: Dict[str, Any]) -> str:
    """GSTIN from a Zoho contact payload (list or detail)."""
    for key in ("gst_no", "gstin", "GSTIN", "tax_reg_no"):
        raw = contact.get(key)
        if raw:
            return normalize_gstin(str(raw))
    tax_info = contact.get("tax_info")
    if isinstance(tax_info, dict):
        for key in ("gst_no", "gstin"):
            raw = tax_info.get(key)
            if raw:
                return normalize_gstin(str(raw))
    return ""


def _list_contacts(*, contact_type: str, search_text: str) -> List[Dict[str, Any]]:
    text = (search_text or "").strip()
    if not text:
        return []
    data = books_request(
        "GET",
        "contacts",
        params={
            "contact_type": contact_type,
            "search_text": text,
        },
    )
    return list(data.get("contacts") or [])


def _contact_number(contact: Dict[str, Any]) -> str:
    return (contact.get("contact_number") or "").strip()


def _fetch_contact(contact_id: str) -> Dict[str, Any]:
    data = books_request("GET", f"contacts/{contact_id}")
    contact = data.get("contact") or {}
    return contact if isinstance(contact, dict) else {}


def _fetch_contact_gstin(contact_id: str) -> str:
    return _contact_gstin(_fetch_contact(contact_id))


def fetch_contact_number(contact_id: str) -> str:
    """Zoho Books contact_number for a contact id."""
    return _contact_number(_fetch_contact(contact_id))


def _select_contact_id_by_gstin(
    contacts: List[Dict[str, Any]], gstin: str
) -> Optional[str]:
    target = normalize_gstin(gstin)
    if not target:
        return None
    matched_ids: List[str] = []
    for c in contacts:
        if _contact_gstin(c) != target:
            continue
        cid = c.get("contact_id")
        if cid is not None:
            matched_ids.append(str(cid))
    if len(matched_ids) == 1:
        return matched_ids[0]
    if len(matched_ids) > 1:
        return None
    return None


def _contact_ids_with_contact_number(
    contacts: List[Dict[str, Any]], contact_number: str
) -> List[str]:
    target = (contact_number or "").strip().casefold()
    if not target:
        return []
    matched_ids: List[str] = []
    for c in contacts:
        if _contact_number(c).casefold() != target:
            continue
        cid = c.get("contact_id")
        if cid is not None:
            matched_ids.append(str(cid))
    return matched_ids


def _list_customer_contacts_for_contact_number(contact_number: str) -> List[Dict[str, Any]]:
    """List Zoho customer contacts that may match a contact_number (e.g. LP_C0220)."""
    code = (contact_number or "").strip()
    if not code:
        return []
    merged: List[Dict[str, Any]] = []
    seen_ids: set[str] = set()

    def add_all(contacts: List[Dict[str, Any]]) -> None:
        for c in contacts:
            cid = c.get("contact_id")
            if cid is None:
                continue
            key = str(cid)
            if key in seen_ids:
                continue
            seen_ids.add(key)
            merged.append(c)

    try:
        data = books_request(
            "GET",
            "contacts",
            params={
                "contact_type": "customer",
                "contact_number": code,
            },
        )
        add_all(list(data.get("contacts") or []))
    except ZohoBooksError:
        pass

    add_all(_list_contacts(contact_type="customer", search_text=code))
    return merged


def search_customer_contact_id_by_client_code(client_code: str) -> Optional[str]:
    """Find a customer contact id by Zoho Books ``contact_number`` (e.g. LP_C0220)."""
    code = (client_code or "").strip()
    if not code:
        return None
    target = code.casefold()
    contacts = _list_customer_contacts_for_contact_number(code)
    matched_ids = _contact_ids_with_contact_number(contacts, code)
    if len(matched_ids) == 1:
        return matched_ids[0]
    if len(matched_ids) > 1:
        return None
    for c in contacts[:15]:
        cid = c.get("contact_id")
        if cid is None:
            continue
        if _contact_number(c).casefold() == target:
            continue
        try:
            if fetch_contact_number(str(cid)).casefold() == target:
                return str(cid)
        except ZohoBooksError:
            continue
    return None


def search_customer_contact_id_by_gstin(gstin: str) -> Optional[str]:
    """Find a customer contact id by GSTIN (exact match on Zoho contact gst_no)."""
    target = normalize_gstin(gstin)
    if not target:
        return None
    contacts = _list_contacts(contact_type="customer", search_text=target)
    picked = _select_contact_id_by_gstin(contacts, target)
    if picked:
        return picked
    if len(contacts) == 1:
        cid = contacts[0].get("contact_id")
        if cid is not None:
            detail_gst = _fetch_contact_gstin(str(cid))
            if detail_gst == target:
                return str(cid)
    for c in contacts[:8]:
        if _contact_gstin(c):
            continue
        cid = c.get("contact_id")
        if cid is None:
            continue
        if _fetch_contact_gstin(str(cid)) == target:
            return str(cid)
    return None


def search_vendor_contact_id(vendor_name: str) -> Optional[str]:
    """Find a vendor contact id by name (best-effort match)."""
    name = (vendor_name or "").strip()
    if not name:
        return None
    contacts = _list_contacts(contact_type="vendor", search_text=name)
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


def search_customer_contact_id(customer_name: str) -> Optional[str]:
    """Find a customer contact id by name (best-effort match)."""
    name = (customer_name or "").strip()
    if not name:
        return None
    contacts = _list_contacts(contact_type="customer", search_text=name)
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


_lr_no_custom_field_id_cache: Optional[str] = None


def resolve_invoice_lr_no_custom_field_id() -> Optional[str]:
    """Zoho custom field id for LR No. on invoices (env or lookup by label)."""
    global _lr_no_custom_field_id_cache
    if ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID:
        return ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID
    if _lr_no_custom_field_id_cache:
        return _lr_no_custom_field_id_cache
    label = (ZOHO_INVOICE_LR_NO_FIELD_LABEL or "LR No.").strip()
    labels_ok = {
        label.lower(),
        "lr no.",
        "lr no",
        "lr number",
        "lr no",
    }
    for module in ("invoices", "invoice"):
        try:
            data = books_request(
                "GET",
                "settings/customfields",
                params={"module": module},
            )
        except ZohoBooksError:
            continue
        for cf in data.get("custom_fields") or []:
            lbl = (cf.get("label") or cf.get("field_name") or "").strip().lower()
            if lbl in labels_ok or "lr" in lbl and "no" in lbl:
                field_id = cf.get("customfield_id")
                if field_id is not None:
                    _lr_no_custom_field_id_cache = str(field_id)
                    return _lr_no_custom_field_id_cache
    return None


_invoice_autonumber_group_id_cache: Optional[str] = None


def list_autonumber_generation_groups() -> List[Dict[str, Any]]:
    """List Zoho Books transaction number series (autonumber generation groups)."""
    last_error: Optional[Exception] = None
    for path in (
        "settings/autonumbergenerationgroups",
        "settings/transactionnumbering",
    ):
        try:
            data = books_request("GET", path)
        except ZohoBooksError as exc:
            last_error = exc
            continue
        for key in (
            "autonumbergenerationgroups",
            "auto_number_generation_groups",
            "transactionnumbering",
            "transaction_number_series",
        ):
            groups = data.get(key)
            if isinstance(groups, list) and groups:
                return groups
        if isinstance(data, list) and data:
            return data
    if last_error:
        raise last_error
    return []


def _autonumber_group_display_name(group: Dict[str, Any]) -> str:
    for key in (
        "autonumbergenerationgroup_name",
        "auto_number_generation_name",
        "name",
        "series_name",
        "prefix_string",
        "title",
    ):
        val = (group.get(key) or "").strip()
        if val:
            return val
    return ""


def _group_includes_invoice_entity(group: Dict[str, Any]) -> bool:
    """True if this transaction series group defines numbering for invoices."""
    rows = group.get("autonumbergenerations") or group.get("auto_number_generations") or []
    if not isinstance(rows, list):
        return False
    for row in rows:
        if not isinstance(row, dict):
            continue
        entity = (row.get("entity_type") or row.get("entity") or "").strip().lower()
        if entity in ("invoice", "invoices"):
            return True
        formatted = (row.get("entity_type_formatted") or "").strip().lower()
        if "invoice" in formatted and "credit" not in formatted:
            return True
    return not rows


def _autonumber_group_id(group: Dict[str, Any]) -> str:
    for key in (
        "autonumbergenerationgroup_id",
        "auto_number_generation_id",
        "autonumbergroup_id",
        "id",
    ):
        val = group.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return ""


def resolve_invoice_autonumber_group_id(*, refresh: bool = False) -> Optional[str]:
    """
    Zoho invoice# series — e.g. "Exim" (LPE/26-27/…) instead of Default Transaction Series.
    Set ZOHO_INVOICE_AUTONUMBER_GROUP_ID or ZOHO_INVOICE_TRANSACTION_SERIES_NAME.
    """
    global _invoice_autonumber_group_id_cache
    if ZOHO_INVOICE_AUTONUMBER_GROUP_ID:
        return ZOHO_INVOICE_AUTONUMBER_GROUP_ID
    if _invoice_autonumber_group_id_cache and not refresh:
        return _invoice_autonumber_group_id_cache

    target = (ZOHO_INVOICE_TRANSACTION_SERIES_NAME or "Exim").strip().lower()
    if not target:
        return None

    try:
        groups = list_autonumber_generation_groups()
    except ZohoBooksError as exc:
        logger.warning("Could not list Zoho autonumber groups: %s", exc)
        return None

    exact: Optional[str] = None
    partial: Optional[str] = None
    for group in groups:
        if not isinstance(group, dict):
            continue
        gid = _autonumber_group_id(group)
        name = (
            (group.get("autonumbergenerationgroup_name") or "")
            or _autonumber_group_display_name(group)
        ).strip().lower()
        if not gid or not name:
            continue
        if name == target:
            exact = gid
            break
        if target in name and not partial and _group_includes_invoice_entity(group):
            partial = gid

    chosen = exact or partial
    if chosen:
        _invoice_autonumber_group_id_cache = chosen
    return chosen


def require_invoice_autonumber_group_id() -> str:
    """Resolve Exim (or configured) series id; raise if missing."""
    group_id = resolve_invoice_autonumber_group_id()
    if group_id:
        return group_id
    label = ZOHO_INVOICE_TRANSACTION_SERIES_NAME or "Exim"
    raise ZohoBooksError(
        f"Zoho transaction series '{label}' was not found. "
        "Set ZOHO_INVOICE_AUTONUMBER_GROUP_ID in .env (from Zoho Settings → "
        "Transaction Number Series) or fix ZOHO_INVOICE_TRANSACTION_SERIES_NAME."
    )


def build_lr_no_custom_fields(lr_no: str) -> List[Dict[str, Any]]:
    """Optional extra LR custom field — only when ``ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID`` is set.

    LR / master number is always sent on the Zoho invoice ``reference_number`` field
    (see ``shipment_reference_number_for_enquiry``). Do not send a label-based custom
    field unless the org has one configured by id (avoids Zoho validation errors).
    """
    value = (lr_no or "").strip()
    if not value or not ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID:
        return []
    return [
        {
            "customfield_id": ZOHO_INVOICE_LR_NO_CUSTOM_FIELD_ID,
            "value": value[:255],
        }
    ]


def create_invoice(
    *,
    customer_id: str,
    invoice_date: str,
    due_date: Optional[str] = None,
    invoice_number: Optional[str] = None,
    reference_number: Optional[str] = None,
    line_items: List[Dict[str, Any]],
    notes: Optional[str] = None,
    place_of_supply: Optional[str] = None,
    currency_code: Optional[str] = None,
    custom_fields: Optional[List[Dict[str, Any]]] = None,
    autonumbergenerationgroup_id: Optional[str] = None,
) -> Dict[str, Any]:
    """Create invoice in Zoho Books.

    When ``place_of_supply`` is omitted (recommended for India GST), Zoho uses the
    customer's ``place_of_contact`` from the contact master.
    """
    body: Dict[str, Any] = {
        "customer_id": customer_id,
        "date": invoice_date,
        "line_items": line_items,
    }
    if due_date:
        body["due_date"] = due_date
    if invoice_number:
        body["invoice_number"] = invoice_number[:50]
    if reference_number:
        body["reference_number"] = reference_number[:100]
    if notes:
        body["notes"] = notes[:1000]
    if place_of_supply:
        body["place_of_supply"] = place_of_supply[:100]
    if currency_code:
        body["currency_code"] = currency_code[:10]
    if custom_fields:
        body["custom_fields"] = custom_fields
    if autonumbergenerationgroup_id:
        body["autonumbergenerationgroup_id"] = str(autonumbergenerationgroup_id)
    return books_request("POST", "invoices", json_body=body)


def get_invoice(invoice_id: str) -> Dict[str, Any]:
    iid = (invoice_id or "").strip()
    if not iid:
        raise ZohoBooksError("invoice_id is required")
    return books_request("GET", f"invoices/{iid}")


def get_invoice_einvoice(invoice_id: str) -> Dict[str, Any]:
    iid = (invoice_id or "").strip()
    if not iid:
        raise ZohoBooksError("invoice_id is required")
    return books_request("GET", f"invoices/{iid}/einvoice")


def push_invoice_einvoice_to_irp(invoice_id: str) -> Dict[str, Any]:
    """Submit invoice e-invoice to India IRP (or UAE Peppol) via Zoho Books."""
    iid = (invoice_id or "").strip()
    if not iid:
        raise ZohoBooksError("invoice_id is required")
    return books_request("POST", f"invoices/{iid}/einvoice/push")


def fetch_invoice_einvoice_from_portal(invoice_id: str) -> Dict[str, Any]:
    """Refresh e-invoice / IRN details from IRP (India) into Zoho Books."""
    iid = (invoice_id or "").strip()
    if not iid:
        raise ZohoBooksError("invoice_id is required")
    return books_request("POST", f"invoices/{iid}/einvoice/fetch")


def void_invoice(invoice_id: str) -> Dict[str, Any]:
    iid = (invoice_id or "").strip()
    if not iid:
        raise ZohoBooksError("invoice_id is required")
    return books_request("POST", f"invoices/{iid}/status/void")


def create_credit_note(
    *,
    customer_id: str,
    credit_note_date: str,
    line_items: List[Dict[str, Any]],
    invoice_id: Optional[str] = None,
    reference_number: Optional[str] = None,
    notes: Optional[str] = None,
    custom_fields: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    body: Dict[str, Any] = {
        "customer_id": customer_id,
        "date": credit_note_date,
        "line_items": line_items,
    }
    if invoice_id:
        body["invoice_id"] = str(invoice_id)
    if reference_number:
        body["reference_number"] = reference_number[:100]
    if notes:
        body["notes"] = notes[:1000]
    if custom_fields:
        body["custom_fields"] = custom_fields
    return books_request("POST", "creditnotes", json_body=body)


def get_bill_payments(bill_id: str) -> Dict[str, Any]:
    """List payments applied to a vendor bill (OAuth: ZohoBooks.bills.READ)."""
    bid = (bill_id or "").strip()
    if not bid:
        raise ZohoBooksError("bill_id is required")
    return books_request("GET", f"bills/{bid}/payments")