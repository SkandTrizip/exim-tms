"""Planned overhead amounts drive economics until Finance books the payment."""

from backend.services.enquiry_economics_service import _sum_overhead_economics


class _Plan:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Pay:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


def test_sum_uses_plan_amount_when_payment_editable(monkeypatch):
    from backend.services import enquiry_economics_service as econ
    from backend.models.final_quote_overhead import FinalQuoteOverhead
    from backend.models.finance import OverheadPayment

    plan = _Plan(
        id=1,
        enquiry_id=10,
        overhead_payment_id=5,
        amount=50000,
        currency="INR",
        cost_impact="add_to_shipping_line",
    )
    pay = _Pay(
        id=5,
        enquiry_id=10,
        amount=10000,
        currency="INR",
        cost_impact="add_to_shipping_line",
        status="to_be_booked",
        utr_number=None,
    )

    class Q:
        def __init__(self, rows):
            self.rows = rows

        def filter(self, *a, **k):
            return self

        def all(self):
            return self.rows

    class DB:
        def query(self, model):
            if model is FinalQuoteOverhead:
                return Q([plan])
            if model is OverheadPayment:
                return Q([pay])
            return Q([])

    monkeypatch.setattr(
        econ,
        "overhead_amount_inr",
        lambda db, eid, amt, cur, impact: float(amt or 0),
    )
    monkeypatch.setattr(
        "backend.services.final_quote_overhead_service.overhead_payment_is_editable",
        lambda p: True,
    )

    cost, deduct = _sum_overhead_economics(DB(), 10)
    assert cost == 50000.0
    assert deduct == 0.0