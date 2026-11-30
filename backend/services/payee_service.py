"""Shared payee resolution for Finance and final-quote overhead sync."""

from __future__ import annotations

from typing import Any, Dict, Optional

from sqlalchemy.orm import Session

from backend.models.payee import Payee


def resolve_payee_for_booking(
    db: Session,
    *,
    payee_id: Optional[int] = None,
    new_payee: Optional[Dict[str, Any]] = None,
    created_by: str = "finance",
) -> Optional[Payee]:
    """Return an existing payee or create one inline when new details are given."""
    if new_payee and new_payee.get("payee_name"):
        name = str(new_payee["payee_name"]).strip()
        existing = db.query(Payee).filter(Payee.payee_name == name).first()
        if existing:
            return existing
        fields = {k: v for k, v in new_payee.items() if v is not None and k != "payee_name"}
        payee = Payee(
            payee_name=name,
            status="pending",
            submitted_by=created_by,
            **fields,
        )
        db.add(payee)
        db.flush()
        return payee
    if payee_id:
        return db.query(Payee).filter(Payee.id == payee_id).first()
    return None