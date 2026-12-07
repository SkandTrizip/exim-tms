"""Zoho OAuth access token via refresh token (Books API)."""

from __future__ import annotations

import time
from typing import Optional

import requests

from backend.config import (
    ZOHO_ACCOUNTS_URL,
    ZOHO_BOOKS_ORG_ID,
    ZOHO_CLIENT_ID,
    ZOHO_CLIENT_SECRET,
    ZOHO_PAYABLES_ENABLED,
    ZOHO_RECEIVABLES_ENABLED,
    ZOHO_REFRESH_TOKEN,
)
from backend.utils.logger import logger

_cached_token: Optional[str] = None
_cached_expires_at: float = 0.0


def zoho_is_configured() -> bool:
    return bool(
        ZOHO_CLIENT_ID
        and ZOHO_CLIENT_SECRET
        and ZOHO_REFRESH_TOKEN
    )


def zoho_payables_enabled() -> bool:
    """True when payables → Zoho Bills sync is allowed (feature flag + OAuth + org)."""
    return bool(
        ZOHO_PAYABLES_ENABLED
        and zoho_is_configured()
        and ZOHO_BOOKS_ORG_ID
    )


def zoho_receivables_enabled() -> bool:
    """True when receivables → Zoho Invoices sync is allowed."""
    return bool(
        ZOHO_RECEIVABLES_ENABLED
        and zoho_is_configured()
        and ZOHO_BOOKS_ORG_ID
    )


def get_zoho_access_token(*, force_refresh: bool = False) -> str:
    if not zoho_is_configured():
        raise RuntimeError(
            "Zoho Books is not configured. Set ZOHO_CLIENT_ID, ZOHO_CLIENT_SECRET, and ZOHO_REFRESH_TOKEN."
        )

    global _cached_token, _cached_expires_at
    now = time.time()
    if not force_refresh and _cached_token and now < (_cached_expires_at - 60):
        return _cached_token

    url = f"{ZOHO_ACCOUNTS_URL.rstrip('/')}/oauth/v2/token"
    resp = requests.post(
        url,
        params={
            "refresh_token": ZOHO_REFRESH_TOKEN,
            "client_id": ZOHO_CLIENT_ID,
            "client_secret": ZOHO_CLIENT_SECRET,
            "grant_type": "refresh_token",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        logger.error("Zoho token refresh failed status=%s body=%s", resp.status_code, resp.text[:500])
        raise RuntimeError(f"Zoho token refresh failed ({resp.status_code})")

    data = resp.json()
    token = data.get("access_token")
    if not token:
        raise RuntimeError(f"Zoho token response missing access_token: {data}")

    expires_in = int(data.get("expires_in") or 3600)
    _cached_token = token
    _cached_expires_at = now + expires_in
    return token