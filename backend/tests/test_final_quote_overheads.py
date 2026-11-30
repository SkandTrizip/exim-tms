"""Planned overheads on final quote sync to Finance overhead_payments."""

from backend.services.enquiry_economics_service import merge_enquiry_economics_components
from backend.services.final_quote_overhead_service import _payment_is_editable


class TestFinalQuoteOverheadHelpers:
    def test_payment_editable_only_when_to_be_booked(self):
        class Row:
            def __init__(self, status, utr=None):
                self.status = status
                self.utr_number = utr

        assert _payment_is_editable(Row("to_be_booked")) is True
        assert _payment_is_editable(Row("paid")) is False
        assert _payment_is_editable(Row("to_be_booked", utr="UTR1")) is False

    def test_economics_includes_overhead_slices_not_in_invoice_path(self):
        """Overheads affect enquiry economics only (same merge path as Finance bookings)."""
        cost, revenue = merge_enquiry_economics_components(
            booking_cancelled=False,
            quote_cost=100_000.0,
            quote_revenue=120_000.0,
            additional_cost=0.0,
            additional_revenue=0.0,
            overhead_cost=2_500.0,
            overhead_deduct=1_000.0,
        )
        assert cost == 102_500.0
        assert revenue == 119_000.0