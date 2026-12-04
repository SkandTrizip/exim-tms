from backend.utils.hsn_sac import igst_percent_for_charge


def test_suez_canal_transit_igst_five_percent_all_jobs():
    assert igst_percent_for_charge("Suez canal transit") == 5.0
    assert igst_percent_for_charge("SUEZ CANAL TRANSIT CHARGE") == 5.0


def test_ocean_freight_still_five_percent():
    assert igst_percent_for_charge("Ocean Freight") == 5.0


def test_bl_fee_eighteen_percent():
    assert igst_percent_for_charge("BL Fee") == 18.0