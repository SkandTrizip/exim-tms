from backend.services.zoho_bill_sync_service import format_shipping_line_zoho_bill_notes


def test_format_shipping_line_zoho_bill_notes_full():
    notes = format_shipping_line_zoho_bill_notes(
        bl_number="HDMUAMDE23257302",
        vessel="SSL GUJARAT",
        voyage="0214W-HO",
        pol="HAZIRA, INDIA",
        pod="SOUTHAMPTON",
    )
    assert notes == (
        "B/L No:-HDMUAMDE23257302, Vessel/Voyage-SSL GUJARAT Voy- 0214W-HO, "
        "POL-HAZIRA, INDIA,  POD-SOUTHAMPTON"
    )


def test_format_shipping_line_zoho_bill_notes_pod_only():
    assert format_shipping_line_zoho_bill_notes(pod="SOUTHAMPTON") == "POD-SOUTHAMPTON"