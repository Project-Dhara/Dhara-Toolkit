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
    columns, _ = _export("Marriage Act", [
        {"value": "Hindu", "code": "H", "definition": "Hindu Marriage Act"},
    ])
    assert columns == ["Marriage Act", "Code (Marriage Act)", "Definition (Marriage Act)"]
