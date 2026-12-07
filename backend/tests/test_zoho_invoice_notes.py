from backend.services.zoho_invoice_sync_service import format_receivable_invoice_notes


def test_receivable_notes_format():
    notes = format_receivable_invoice_notes(
        origin="MUNDRA",
        destination="CAUCEDO",
        vessel="CMA CGM MEDEA",
        reference_number="EID1002622",
    )
    assert notes == "MUNDRA to CAUCEDO, Vessel-CMA CGM MEDEA, Reference Number-EID1002622"