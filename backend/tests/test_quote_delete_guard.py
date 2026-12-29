from unittest.mock import MagicMock

from backend.models.enquiry import Enquiry
from backend.services.enquiry_service import update_enquiry_logic
from backend.services.quote_service import quote_delete_block_reason
from backend.services.final_quote_overhead_service import overhead_payment_is_editable


class TestQuoteDeleteBlockReason:
    def test_draft_with_no_ops_may_be_deleted(self):
        assert (
            quote_delete_block_reason(
                status="draft",
                enquiry_stage=1,
                has_documents=False,
                has_invoices=False,
                has_final_quote=False,
            )
            is None
        )

    def test_accepted_quote_is_locked(self):
        reason = quote_delete_block_reason(
            status="accepted",
            enquiry_stage=1,
            has_documents=False,
            has_invoices=False,
            has_final_quote=False,
        )
        assert reason == "Confirmed quotes cannot be deleted."

    def test_tracking_stage_is_locked(self):
        reason = quote_delete_block_reason(
            status="draft",
            enquiry_stage=3,
            has_documents=False,
            has_invoices=False,
            has_final_quote=False,
        )
        assert "tracking" in reason.lower()

    def test_documents_lock_even_if_still_draft(self):
        reason = quote_delete_block_reason(
            status="draft",
            enquiry_stage=2,
            has_documents=True,
            has_invoices=False,
            has_final_quote=False,
        )
        assert "documents" in reason.lower()

    def test_invoices_lock(self):
        reason = quote_delete_block_reason(
            status="sent",
            enquiry_stage=2,
            has_documents=False,
            has_invoices=True,
            has_final_quote=False,
        )
        assert "invoice" in reason.lower()

    def test_final_quote_lock(self):
        reason = quote_delete_block_reason(
            status="draft",
            enquiry_stage=2,
            has_documents=False,
            has_invoices=False,
            has_final_quote=True,
        )
        assert "final" in reason.lower()


class TestDestructiveLocks:
    def test_paid_overhead_payment_is_not_deletable(self):
        class Row:
            status = "paid"
            utr_number = None

        assert overhead_payment_is_editable(Row()) is False

    def test_booked_overhead_payment_is_not_deletable(self):
        class Row:
            status = "booked"
            utr_number = None

        assert overhead_payment_is_editable(Row()) is False

    def test_enquiry_update_drops_is_void(self):
        enquiry = Enquiry(client_name="Old", is_void=False, stage=3)
        db = MagicMock()
        db.query.return_value.filter.return_value.first.return_value = enquiry

        update_enquiry_logic(db, 1, {"client_name": "Acme", "is_void": True})

        assert enquiry.client_name == "Acme"
        assert enquiry.is_void is False
