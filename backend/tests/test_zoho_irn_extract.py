from backend.services.zoho_invoice_sync_service import extract_irn_from_zoho_payload


def test_extract_irn_from_einvoice_uuid():
    irn = "a" * 64
    payload = {"einvoice": {"uuid": irn, "ack_no": "123"}}
    assert extract_irn_from_zoho_payload(payload) == irn.lower()


def test_extract_irn_from_nested_invoice():
    irn = "b" * 64
    payload = {"invoice": {"einvoice_details": {"irn": irn}}}
    assert extract_irn_from_zoho_payload(payload) == irn.lower()


def test_extract_irn_from_inv_ref_num():
    irn = "c" * 64
    payload = {"invoice": {"einvoice_details": {"inv_ref_num": irn}}}
    assert extract_irn_from_zoho_payload(payload) == irn.lower()