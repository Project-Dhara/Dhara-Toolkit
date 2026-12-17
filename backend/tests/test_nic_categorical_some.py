"""Pipeline tests: NIC_Test_Some_Categorical_Variables (labels + measures).

Run: ``python -m pytest tests/test_nic_categorical_some.py -v``
"""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.services.classification.classifications import _classifications_from_table_data
from app.services.classification import classifications as cls_mod
from tests.nic_categorical_helpers import (
    SOME_CAT_CSV,
    SOME_CATEGORICAL,
    SOME_NUMERIC,
    assert_csv_pre_validation,
    column_names_from_upload,
    dim_keys,
    load_table_from_csv,
    nic_probe_hit,
    nic_probe_miss,
    require_fixture,
    run_csv_upload,
    validated_table_as_dict_rows,
    first_validated_table,
)


def test_some_categorical_csv_pre_validation():
    assert_csv_pre_validation(SOME_CAT_CSV)


def test_some_categorical_csv_upload_pipeline():
    run_csv_upload(SOME_CAT_CSV)


def test_some_categorical_upload_preserves_mixed_headers():
    result = run_csv_upload(SOME_CAT_CSV)
    names = column_names_from_upload(result)
    assert SOME_CATEGORICAL | SOME_NUMERIC <= names


def test_some_categorical_keeps_state_drops_measures(monkeypatch):
    path = require_fixture(SOME_CAT_CSV)
    monkeypatch.setattr(cls_mod, "_probe_column_values", nic_probe_miss)
    dims = _classifications_from_table_data([load_table_from_csv(path)])
    keys = dim_keys(dims)
    assert "Operating_State" in keys
    assert "Primary_Business_Activity" not in keys
    assert keys.isdisjoint(SOME_NUMERIC)


def test_some_categorical_keeps_activity_on_nic_probe_hit(monkeypatch):
    path = require_fixture(SOME_CAT_CSV)
    monkeypatch.setattr(cls_mod, "_probe_column_values", nic_probe_hit)
    dims = _classifications_from_table_data([load_table_from_csv(path)])
    keys = dim_keys(dims)
    assert SOME_CATEGORICAL <= keys
    assert keys.isdisjoint(SOME_NUMERIC)
    assert len(dims["Operating_State"]) == 10


def test_some_categorical_upload_then_classify(monkeypatch):
    path = require_fixture(SOME_CAT_CSV)
    result = run_csv_upload(path)
    table = validated_table_as_dict_rows(first_validated_table(result))
    monkeypatch.setattr(cls_mod, "_probe_column_values", nic_probe_hit)
    dims = _classifications_from_table_data([table])
    keys = dim_keys(dims)
    assert SOME_CATEGORICAL <= keys
    assert keys.isdisjoint(SOME_NUMERIC)


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[1] / "data" / "nic_2008_concordance.csv").is_file(),
    reason="bundled NIC concordance missing",
)
def test_some_categorical_activity_kept_with_real_concordance():
    """Real NIC probe should rescue Primary_Business_Activity free-text titles."""
    path = require_fixture(SOME_CAT_CSV)
    dims = _classifications_from_table_data([load_table_from_csv(path)])
    keys = dim_keys(dims)
    assert "Operating_State" in keys
    assert "Primary_Business_Activity" in keys
    assert keys.isdisjoint(SOME_NUMERIC)
