from backend.services.invoice_tracker_service import tracker_invoice_number


class _Inv:
    def __init__(self, **kwargs):
        for k, v in kwargs.items():
            setattr(self, k, v)


def test_tracker_shows_customer_invoice_when_zoho_pending():
    inv = _Inv(
        invoice_number="ATLAS-42",
        zoho_invoice_number=None,
        zoho_books_invoice_id=None,
        customer_invoice_no="CUST-INV-9001",
    )
    assert tracker_invoice_number(inv) == "CUST-INV-9001"


def test_tracker_shows_legacy_lpe_before_zoho_booking():
    inv = _Inv(
        invoice_number="LPE/26-27/00099",
        zoho_invoice_number=None,
        zoho_books_invoice_id=None,
        customer_invoice_no=None,
    )
    assert tracker_invoice_number(inv) == "LPE/26-27/00099"