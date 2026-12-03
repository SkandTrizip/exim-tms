from datetime import date

from backend.services.zoho_bill_utr_sync_service import (
    merge_overhead_utr,
    merge_shipping_utrs,
)


def test_merge_shipping_utrs_adds_new_reference():
    utrs, dates, changed = merge_shipping_utrs(
        ["EXISTING"],
        [date(2025, 1, 1)],
        [{"reference_number": "UTR999", "date": "2025-06-15"}],
    )
    assert changed is True
    assert utrs == ["EXISTING", "UTR999"]
    assert dates == [date(2025, 1, 1), date(2025, 6, 15)]


def test_merge_shipping_utrs_idempotent():
    utrs, dates, changed = merge_shipping_utrs(
        ["UTR999"],
        [date(2025, 6, 15)],
        [{"reference_number": "UTR999", "date": "2025-06-15"}],
    )
    assert changed is False
    assert utrs == ["UTR999"]


def test_merge_overhead_utr_comma_join():
    utr, pay_date, changed = merge_overhead_utr(
        None,
        None,
        [
            {"reference_number": "A", "date": "2025-03-01"},
            {"reference_number": "B", "date": "2025-03-02"},
        ],
    )
    assert changed is True
    assert utr == "A, B"
    assert pay_date == date(2025, 3, 2)