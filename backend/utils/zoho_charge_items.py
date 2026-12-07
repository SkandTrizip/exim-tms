"""Zoho Books item names — charges on this list keep their own line title; others roll into Other Charges."""

from __future__ import annotations

import re
from typing import FrozenSet, Tuple

# Primary names as in Zoho Books (user master list).
ZOHO_NAMED_CHARGE_ITEMS: Tuple[str, ...] = (
    "Air Freight",
    "BL Fee",
    "Courier Charges",
    "Detention Charges",
    "Facilitation Charge",
    "MADATORY CHARGES",
    "MANDATORY CHARGES",
    "MUC",
    "Ocean Freight",
    "Origin THC",
    "Other Charges",
    "Seal Charges",
)

# Extra spellings seen on quotes / defaults (still map to a named Zoho item).
_ALIASES_TO_CANONICAL: Tuple[Tuple[str, str], ...] = (
    (r"^seal charge(s)?$", "Seal Charges"),
    (r"^bl fee$", "BL Fee"),
    (r"^bl charges?$", "BL Fee"),
    (r"^air freight$", "Air Freight"),
    (r"^ocean freight$", "Ocean Freight"),
    (r"^origin thc$", "Origin THC"),
    (r"^origin terminal\b", "Origin THC"),
    (r"^facilitation charge(s)?$", "Facilitation Charge"),
    (r"^courier charges?$", "Courier Charges"),
    (r"^detention charges?$", "Detention Charges"),
    (r"^mandatory charges$", "MANDATORY CHARGES"),
    (r"^madatory charges$", "MADATORY CHARGES"),
    (r"^muc$", "MUC"),
    (r"^other charges$", "Other Charges"),
)


def _normalize_key(description: str) -> str:
    return " ".join((description or "").strip().lower().split())


def _canonical_keys() -> FrozenSet[str]:
    keys = {_normalize_key(name) for name in ZOHO_NAMED_CHARGE_ITEMS}
    return frozenset(keys)


_CANONICAL_KEYS = _canonical_keys()


def is_zoho_named_charge(description: str) -> bool:
    """True if this charge should appear under its own Zoho item (not wrapped in Other Charges)."""
    raw = (description or "").strip()
    if not raw:
        return False
    key = _normalize_key(raw)
    if key in _CANONICAL_KEYS:
        return True
    for pattern, _canonical in _ALIASES_TO_CANONICAL:
        if re.match(pattern, key, re.IGNORECASE):
            return True
    for canon in ZOHO_NAMED_CHARGE_ITEMS:
        base = _normalize_key(canon)
        if key == base:
            return True
        # e.g. "Detention Charges - Domestic", "Loading Charges - Domestic"
        if key.startswith(base + " -") or key.startswith(base + "-"):
            return True
        if key.startswith(base + " "):
            suffix = key[len(base) :].strip()
            if suffix.startswith("-"):
                return True
    return False


def zoho_display_description(description: str) -> str:
    """Item title as booked in Zoho Books."""
    desc = (description or "Charge").strip()
    lower = desc.lower()
    if lower.startswith("other charges ("):
        return desc
    if is_zoho_named_charge(desc):
        return desc
    return f"Other Charges ({desc})"