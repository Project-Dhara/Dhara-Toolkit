"""Shared helpers for NIC categorical pipeline tests.

Inputs are the e2e CSV cases in ``tests/fixtures/e2e/catalogue/csv/`` (one copy
of each file, byte for byte as the team supplied it).
"""
from __future__ import annotations

import csv
from pathlib import Path

from app.services.ingestion import csv as ingest_csv
from app.services.ingestion.spreadsheet_pipeline import run_spreadsheet_upload_pipeline

CSV_CASES = Path(__file__).resolve().parent / "fixtures" / "e2e" / "catalogue" / "csv"

ALL_CAT_CSV = CSV_CASES / "nic-all-categorical" / "NIC_Test_All_Categorical_Variables.csv"
NO_CAT_CSV = CSV_CASES / "nic-no-categorical" / "NIC_Test_No_Categorical_Variables.csv"
SOME_CAT_CSV = CSV_CASES / "nic-some-categorical" / "NIC_Test_Some_Categorical_Variables.csv"

ALL_SHORT_CATEGORICAL = frozenset({
    "Broad_Business_Type",
    "Customer_Segment",
    "Establishment_Type",
    "Enterprise_Size",
    "Market_Orientation",
    "Operating_State",
})
ALL_ACTIVITY_CATEGORICAL = frozenset({
    "Primary_Business_Activity",
    "Secondary_Business_Activity",
})
SOME_CATEGORICAL = frozenset({"Primary_Business_Activity", "Operating_State"})
SOME_NUMERIC = frozenset({
    "Employee_Count",
    "Annual_Turnover_Lakh",
    "Monthly_Output_Units",
})
NO_CATEGORICAL_COLS = frozenset({
    "Annual_Turnover_Lakh",
    "Employee_Count",
    "Monthly_Production_Units",
    "Operating_Days_Per_Year",
    "Average_Monthly_Operating_Expense_Lakh",
})

EXPECTED_ROW_COUNT = 100


def require_fixture(path: Path) -> Path:
    # Fail, never skip: a missing fixture must not turn into a silent green.
    assert path.is_file(), f"missing fixture {path}"
    return path


def load_table_from_csv(path: Path) -> dict:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = [dict(row) for row in reader]
        columns = list(reader.fieldnames or [])
    assert columns, f"no header in {path.name}"
    assert rows, f"no data rows in {path.name}"
    return {"title": path.stem, "columns": columns, "rows": rows}


def col_name(col) -> str:
    if isinstance(col, dict):
        return str(col.get("name") or "").strip()
    return str(col or "").strip()


def table_count(result: dict) -> int:
    return sum(len(page.get("tables") or []) for page in (result or {}).values())


def assert_rows_match_columns(result: dict) -> None:
    for page in (result or {}).values():
        for t in page.get("tables") or []:
            cols = t.get("columns") or []
            n = len(cols)
            assert n >= 1, "table has no columns"
            for i, row in enumerate(t.get("rows") or []):
                assert len(row) == n, f"row {i} width {len(row)} != {n}"


def first_validated_table(result: dict) -> dict:
    for page in (result or {}).values():
        tables = page.get("tables") or []
        if tables:
            return tables[0]
    raise AssertionError("no validated tables")


def validated_table_as_dict_rows(table: dict) -> dict:
    columns = [col_name(c) for c in (table.get("columns") or [])]
    rows = []
    for row in table.get("rows") or []:
        if isinstance(row, dict):
            rows.append(row)
        else:
            rows.append({
                columns[j]: (row[j] if j < len(row) else None)
                for j in range(len(columns))
            })
    return {
        "title": table.get("title") or "",
        "columns": columns,
        "rows": rows,
    }


def dim_keys(dims: dict) -> set[str]:
    return set(dims.keys())


def nic_probe_hit(_values):
    return {
        "matchable": True,
        "suggest_candidates": [{"standard_id": "nic_2008", "name": "NIC 2008"}],
        "best_hits": 5,
        "partial_candidates": [],
    }


def nic_probe_miss(_values):
    return {
        "matchable": False,
        "suggest_candidates": [],
        "best_hits": 0,
        "partial_candidates": [],
    }


def assert_csv_pre_validation(path: Path) -> None:
    path = require_fixture(path)
    pre = ingest_csv.ingest_path(path)
    assert pre.get("source_type") == "csv"
    assert len(pre.get("pages_grouped") or {}) == 1
    cand = pre["pages_grouped"][1][0]
    assert cand.get("method") == "csv_grid"
    df = cand.get("df")
    assert df is not None and len(df) == EXPECTED_ROW_COUNT
    assert len(df.columns) >= 1


def run_csv_upload(path: Path) -> dict:
    path = require_fixture(path)
    result = run_spreadsheet_upload_pipeline(path, "csv", api_key=None)
    assert table_count(result) >= 1
    assert_rows_match_columns(result)
    table = first_validated_table(result)
    assert table.get("source_type") == "csv"
    assert len(table.get("rows") or []) == EXPECTED_ROW_COUNT
    return result


def column_names_from_upload(result: dict) -> set[str]:
    table = first_validated_table(result)
    return {col_name(c) for c in table.get("columns") or []}