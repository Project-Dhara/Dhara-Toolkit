"""Download headers follow the standard a column's codes came from, not the
process-wide active standard (desktop: matching runs in the worker process)."""
import pytest

from app.services.catalogue.group_export import append_code_definition_columns
from app.services.classification import nco_matching as matching
from app.services.classification.standard_config import NCO_2015, NIC_2008, NIC_2025


@pytest.fixture(autouse=True)
def _active_nco():
    matching.set_active_config_key(NCO_2015.id)
    yield
    matching.set_active_config_key(NCO_2015.id)


def _export(col, entries):
    rows = [{col: e["value"]} for e in entries]
    columns, out = append_code_definition_columns([col], rows, {col: entries})
    return columns, out


def test_nic_2008_codes_get_nic_2008_headers_while_active_is_nco():
    columns, rows = _export("Industry", [
        {"value": "Growing of wheat", "code": "01111", "definition": "Growing of wheat"},
        {"value": "Cement", "code": "2394", "definition": "Manufacture of cement, lime and plaster"},
    ])
    assert columns == ["Industry", "NIC 2008 codes", "NIC 2008 definition"]
    assert rows[0]["NIC 2008 codes"] == "01111"


def test_nic_2025_codes_get_nic_2025_headers():
    columns, _ = _export("Industry", [
        {"value": "Growing of wheat", "code": "011101", "definition": "Growing of wheat"},
    ])
    assert columns == ["Industry", "NIC 2025 codes", "NIC 2025 definition"]


def test_nco_codes_keep_nco_headers_even_when_active_is_nic():
    matching.set_active_config_key(NIC_2008.id)
    columns, _ = _export("Occupation", [
        {"value": "Physicist", "code": "2111.0100", "definition": "Physicist, General"},
    ])
    assert columns == ["Occupation", "NCO 2015 codes", "NCO definition"]


def test_codes_shared_by_both_nic_years_prefer_active_then_2008():
    entries = [{"value": "Cement", "code": "2394",
                "definition": "Manufacture of cement, lime and plaster"}]
    assert _export("Industry", entries)[0][1] == "NIC 2008 codes"
    matching.set_active_config_key(NIC_2025.id)
    assert _export("Industry", entries)[0][1] == "NIC 2025 codes"


def test_unrecognised_codes_fall_back_to_active_standard():
    columns, _ = _export("Occupation", [
        {"value": "Custom", "code": "ZZ-9", "definition": "Steward code"},
    ])
    assert columns == ["Occupation", "NCO 2015 codes", "NCO definition"]


def test_non_standard_columns_unchanged():
    # Avoid single-letter codes like "H" — those are real NIC section codes.
    columns, _ = _export("Marriage Act", [
        {"value": "Hindu", "code": "HMA-1955", "definition": "Hindu Marriage Act"},
    ])
    assert columns == ["Marriage Act", "Code (Marriage Act)", "Definition (Marriage Act)"]


def test_description_column_with_nic_2008_codes_gets_branded_headers():
    """Leaf name Description is not Industry/Occupation; brand from filled codes."""
    columns, rows = _export("Description", [
        {"value": "Wholesale Trade in Fuel", "code": "46101",
         "definition": "Activities of commission agents, brokers dealing in wholesale trade of agricultural raw material, live animals, food, beverages, intoxicants and textiles"},
        {"value": "Electricity", "code": "35",
         "definition": "Electricity, gas, steam and air conditioning supply"},
    ])
    assert columns == ["Description", "NIC 2008 codes", "NIC 2008 definition"]
    assert rows[0]["NIC 2008 codes"] == "46101"


def test_description_column_without_recognisable_codes_stays_generic():
    columns, _ = _export("Description", [
        {"value": "Food Products", "code": "", "definition": ""},
        {"value": "Custom", "code": "ZZ-LOCAL", "definition": "Steward only"},
    ])
    assert columns == ["Description", "Code (Description)", "Definition (Description)"]


def test_sex_code_one_stays_generic_not_nco():
    """NCO division code ``1`` must not brand a Sex column as NCO 2015."""
    columns, rows = _export("Sex", [
        {"value": "Male", "code": "1", "definition": "Male"},
    ])
    assert columns == ["Sex", "Code (Sex)", "Definition (Sex)"]
    assert rows[0]["Code (Sex)"] == "1"
