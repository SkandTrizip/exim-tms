from backend.utils.zoho_charge_items import is_zoho_named_charge, zoho_display_description


def test_named_items_keep_title():
    assert zoho_display_description("Ocean Freight") == "Ocean Freight"
    assert zoho_display_description("Origin THC") == "Origin THC"
    assert zoho_display_description("Detention Charges - Domestic") == "Detention Charges - Domestic"
    assert zoho_display_description("Seal Charge") == "Seal Charge"
    assert is_zoho_named_charge("MUC") is True


def test_unknown_wrapped_as_other_charges():
    assert zoho_display_description("AMS FEE") == "Other Charges (AMS FEE)"
    assert zoho_display_description("Seaway") == "Other Charges (Seaway)"
    assert zoho_display_description("BL") == "Other Charges (BL)"
    assert zoho_display_description("Loading Charges") == "Other Charges (Loading Charges)"
    assert zoho_display_description("HPOD Delay charges") == "Other Charges (HPOD Delay charges)"
    assert zoho_display_description("Lorry Hire - Charges") == "Other Charges (Lorry Hire - Charges)"
    assert zoho_display_description("PDD Penalty charges") == "Other Charges (PDD Penalty charges)"