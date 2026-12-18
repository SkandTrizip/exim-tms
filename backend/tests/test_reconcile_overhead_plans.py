from backend.services.final_quote_overhead_service import reconcile_planned_overheads_to_payments


class _Plan:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Pay:
    def __init__(self, **kw):
        for k, v in kw.items():
            setattr(self, k, v)


class _Q:
    def __init__(self, rows):
        self._rows = rows

    def filter(self, *args, **kwargs):
        return self

    def first(self):
        return self._rows[0] if self._rows else None

    def all(self):
        return self._rows


class _DB:
    def __init__(self, plans, payments):
        self.plans = plans
        self.payments = {p.id: p for p in payments}

    def query(self, model):
        name = getattr(model, "__name__", str(model))
        if "FinalQuoteOverhead" in name:
            return _Q(self.plans)
        if "OverheadPayment" in name:
            pay_id = None

            class _FilterQ(_Q):
                def filter(self, *a, **k):
                    return self

            return _FilterQ([])

        return _Q([])


def test_reconcile_updates_editable_payment_amount(monkeypatch):
    from backend.services import final_quote_overhead_service as mod
    from backend.models.final_quote_overhead import FinalQuoteOverhead
    from backend.models.finance import OverheadPayment

    pay = _Pay(id=7, amount=1000, currency="INR", cost_impact="add_to_shipping_line", status="to_be_booked", utr_number=None)
    plan = _Plan(
        id=1,
        enquiry_id=99,
        overhead_payment_id=7,
        amount=2500,
        currency="INR",
        cost_impact="add_to_shipping_line",
    )

    class DB:
        def query(self, model):
            if model is FinalQuoteOverhead:
                return _Q([plan])
            if model is OverheadPayment:

                class PQ(_Q):
                    def filter(self, *a, **k):
                        return _Q([pay])

                return PQ([])

            return _Q([])

    n = mod.reconcile_planned_overheads_to_payments(DB(), 99)
    assert n == 1
    assert pay.amount == 2500


def test_propagate_master_updates_editable_booking_amount():
    from backend.services import final_quote_overhead_service as mod
    from backend.models.final_quote_overhead import FinalQuoteOverhead
    from backend.models.finance import OverheadPayment

    pay = _Pay(
        id=3,
        enquiry_id=42,
        amount=1000,
        currency="INR",
        overhead_name="OV079",
        description=None,
        status="to_be_booked",
        utr_number=None,
    )

    class DB:
        def query(self, model):
            if model is OverheadPayment:
                class PQ(_Q):
                    def filter(self, *a, **k):
                        return _Q([pay])
                return PQ([])
            if model is FinalQuoteOverhead:
                class FQ(_Q):
                    def filter(self, *a, **k):
                        return _Q([])
                return FQ([])
            return _Q([])

    ids = mod.propagate_overhead_master_to_bookings(DB(), 9, amount=4500)
    assert ids == [42]
    assert pay.amount == 4500