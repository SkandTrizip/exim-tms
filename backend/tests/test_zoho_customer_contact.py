from backend.services.zoho_books_client import (
    _contact_ids_with_contact_number,
    _select_contact_id_by_gstin,
    normalize_gstin,
)


def test_normalize_gstin_strips_and_uppercases():
    assert normalize_gstin(" 24aadcv0873a1zr ") == "24AADCV0873A1ZR"
    assert normalize_gstin("24AADCV0873A1ZR") == "24AADCV0873A1ZR"


def test_select_contact_id_by_gstin_exact_single_match():
    contacts = [
        {"contact_id": "1", "contact_name": "Vendor A", "gst_no": "24AADCV0873A1ZR"},
        {"contact_id": "2", "contact_name": "Vendor B", "gst_no": "27AAACM0000A1Z1"},
    ]
    assert _select_contact_id_by_gstin(contacts, "24AADCV0873A1ZR") == "1"


def test_select_contact_id_by_gstin_ambiguous_returns_none():
    contacts = [
        {"contact_id": "1", "gst_no": "24AADCV0873A1ZR"},
        {"contact_id": "2", "gst_no": "24AADCV0873A1ZR"},
    ]
    assert _select_contact_id_by_gstin(contacts, "24AADCV0873A1ZR") is None


def test_contact_ids_with_contact_number_exact_match():
    contacts = [
        {"contact_id": "99", "contact_number": "LP_C0220"},
        {"contact_id": "100", "contact_number": "LP_C0221"},
    ]
    assert _contact_ids_with_contact_number(contacts, "LP_C0220") == ["99"]
    assert _contact_ids_with_contact_number(contacts, "lp_c0220") == ["99"]


def test_select_contact_id_by_gstin_no_match_returns_none():
    contacts = [{"contact_id": "1", "gst_no": "27AAACM0000A1Z1"}]
    assert _select_contact_id_by_gstin(contacts, "24AADCV0873A1ZR") is None