"""Pipeline tests: NIC_Test_All_Categorical_Variables (label-only columns).

Run: ``python -m pytest tests/test_nic_categorical_all.py -v``
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.services.classification.classifications import _classifications_from_table_data
from app.services.classification import classifications as cls_mod
from tests.nic_categorical_helpers import (
    ALL_ACTIVITY_CATEGORICAL,
    ALL_CAT_CSV,
    ALL_SHORT_CATEGORICAL,
    NO_CATEGORICAL_COLS,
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


def test_all_categorical_csv_pre_validation():
    assert_csv_pre_validation(ALL_CAT_CSV)


def test_all_categorical_csv_upload_pipeline():
    run_csv_upload(ALL_CAT_CSV)


def test_all_categorical_upload_preserves_headers():
    result = run_csv_upload(ALL_CAT_CSV)
    names = column_names_from_upload(result)
    assert ALL_SHORT_CATEGORICAL | ALL_ACTIVITY_CATEGORICAL <= names


def test_all_categorical_keeps_short_label_dimensions(monkeypatch):
    """Without catalogue hits, long activity titles drop; short labels stay."""
    path = require_fixture(ALL_CAT_CSV)
    monkeypatch.setattr(cls_mod, "_probe_column_values", nic_probe_miss)
    dims = _classifications_from_table_data([load_table_from_csv(path)])
    keys = dim_keys(dims)
    assert ALL_SHORT_CATEGORICAL <= keys
    assert keys.isdisjoint(ALL_ACTIVITY_CATEGORICAL)
    assert keys.isdisjoint(NO_CATEGORICAL_COLS)


def test_all_categorical_keeps_activity_columns_on_nic_probe_hit(monkeypatch):
    path = require_fixture(ALL_CAT_CSV)
    monkeypatch.setattr(cls_mod, "_probe_column_values", nic_probe_hit)
    dims = _classifications_from_table_data([load_table_from_csv(path)])
    keys = dim_keys(dims)
    assert ALL_SHORT_CATEGORICAL | ALL_ACTIVITY_CATEGORICAL <= keys
    assert len(dims["Primary_Business_Activity"]) == 100
    assert len(dims["Secondary_Business_Activity"]) == 100
    assert len(dims["Operating_State"]) == 10


def test_all_categorical_upload_then_classify(monkeypatch):
    path = require_fixture(ALL_CAT_CSV)
    result = run_csv_upload(path)
    table = validated_table_as_dict_rows(first_validated_table(result))
    monkeypatch.setattr(cls_mod, "_probe_column_values", nic_probe_hit)
    dims = _classifications_from_table_data([table])
    assert ALL_SHORT_CATEGORICAL | ALL_ACTIVITY_CATEGORICAL <= dim_keys(dims)
