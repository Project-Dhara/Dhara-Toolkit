"""Pipeline tests: NIC_Test_No_Categorical_Variables (numeric-only columns).

Run: ``python -m pytest tests/test_nic_categorical_no.py -v``
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from app.services.classification.classifications import _classifications_from_table_data
from tests.nic_categorical_helpers import (
    NO_CAT_CSV,
    NO_CATEGORICAL_COLS,
    assert_csv_pre_validation,
    column_names_from_upload,
    first_validated_table,
    load_table_from_csv,
    require_fixture,
    run_csv_upload,
    validated_table_as_dict_rows,
)


def test_no_categorical_csv_pre_validation():
    assert_csv_pre_validation(NO_CAT_CSV)


def test_no_categorical_csv_upload_pipeline():
    run_csv_upload(NO_CAT_CSV)


def test_no_categorical_upload_preserves_numeric_headers():
    result = run_csv_upload(NO_CAT_CSV)
    names = column_names_from_upload(result)
    assert NO_CATEGORICAL_COLS <= names


def test_no_categorical_yields_empty_classifications():
    path = require_fixture(NO_CAT_CSV)
    dims = _classifications_from_table_data([load_table_from_csv(path)])
    assert dims == {}


def test_no_categorical_upload_then_classify_empty():
    path = require_fixture(NO_CAT_CSV)
    result = run_csv_upload(path)
    table = validated_table_as_dict_rows(first_validated_table(result))
    assert _classifications_from_table_data([table]) == {}
