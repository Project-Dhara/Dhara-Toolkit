"""Positional row storage — repeated leaf names must not collapse on export.

Fixtures use generic band/leaf labels only. No real dataset titles or filenames.
"""
from __future__ import annotations

from io import BytesIO

import openpyxl

from app.services.catalogue.group_export import (
    _is_stub_index_row,
    _rebuild_rows_from_source_excel_positional,
    append_code_definition_columns,
)
from app.services.catalogue.row_storage import (
    cell_at,
    iter_row_values,
    pos_key,
    public_row_view,
    row_has_positional_keys,
    row_to_positional_dict,
    set_cell,
)
from app.services.classification.classifications import _classifications_from_table_data
from app.services.ingestion.wizard.table_export import table_to_excel_bytes


def _two_band_measure_columns():
    """Unique key + the same three leaves under Band A and Band B."""
    return [
        {"name": "Key", "header_path": ["Key"]},
        {"name": "Leaf1", "header_path": ["Band A", "Leaf1"]},
        {"name": "Leaf2", "header_path": ["Band A", "Leaf2"]},
        {"name": "Leaf3", "header_path": ["Band A", "Leaf3"]},
        {"name": "Leaf1", "header_path": ["Band B", "Leaf1"]},
        {"name": "Leaf2", "header_path": ["Band B", "Leaf2"]},
        {"name": "Leaf3", "header_path": ["Band B", "Leaf3"]},
    ]


def _two_band_names():
    return [c["name"] for c in _two_band_measure_columns()]


def _two_band_values():
    # Distinct left vs right band so collapse would be obvious.
    return ["k1", 10, 12, 22, 4.1, 5.0, 4.6]


def test_row_to_positional_keeps_repeated_leaf_values():
    names = _two_band_names()
    row = row_to_positional_dict(_two_band_values(), names)
    assert row_has_positional_keys(row, 7)
    assert row[pos_key(1)] == 10
    assert row[pos_key(4)] == 4.1
    assert "Leaf1" not in row  # duplicated leaf — no name key
    assert row["Key"] == "k1"


def test_iter_row_values_repeated_leaves_survive_excel_roundtrip():
    names = _two_band_names()
    values = _two_band_values()
    row = row_to_positional_dict(values, names)
    assert iter_row_values(row, names) == values

    table = {
        "title": "Generic two-band table",
        "columns": _two_band_measure_columns(),
        "rows": [row],
    }
    xlsx = table_to_excel_bytes(table)
    wb = openpyxl.load_workbook(BytesIO(xlsx), data_only=True)
    ws = wb.active
    # header depth 2 → data on row 3
    data_row = [ws.cell(3, c).value for c in range(1, 8)]
    assert data_row[1] == 10
    assert data_row[4] == 4.1
    assert data_row[2] == 12
    assert data_row[5] == 5.0


def test_unique_columns_plus_two_repeated_bands_roundtrip():
    """Unique leading columns + two repeated-leaf bands (generic shape)."""
    cols = [
        {"name": "Period", "header_path": ["Period"]},
        {"name": "All", "header_path": ["All"]},
        {"name": "Leaf1", "header_path": ["Group X", "Leaf1"]},
        {"name": "Leaf2", "header_path": ["Group X", "Leaf2"]},
        {"name": "Leaf3", "header_path": ["Group X", "Leaf3"]},
        {"name": "Leaf1", "header_path": ["Group Y", "Leaf1"]},
        {"name": "Leaf2", "header_path": ["Group Y", "Leaf2"]},
        {"name": "Leaf3", "header_path": ["Group Y", "Leaf3"]},
    ]
    names = [c["name"] for c in cols]
    values = [2001, 100, 11, 9, 20, 5, 3, 8]
    row = row_to_positional_dict(values, names)
    assert row["Period"] == 2001
    assert row["All"] == 100
    assert "Leaf1" not in row
    assert iter_row_values(row, names) == values

    xlsx = table_to_excel_bytes({"title": "Generic", "columns": cols, "rows": [row]})
    ws = openpyxl.load_workbook(BytesIO(xlsx), data_only=True).active
    data_row = [ws.cell(3, c).value for c in range(1, 9)]
    assert data_row[2] == 11
    assert data_row[5] == 5


def test_ragged_short_and_long_list_rows():
    names = ["A", "B", "C"]
    short = row_to_positional_dict([1], names)
    assert short[pos_key(0)] == 1
    assert short[pos_key(1)] is None
    assert short[pos_key(2)] is None
    assert cell_at(short, names, 5) is None

    long = row_to_positional_dict([1, 2, 3, 4, 5], names)
    assert iter_row_values(long, names) == [1, 2, 3]
    assert pos_key(3) not in long


def test_name_key_write_dead_without_set_cell():
    names = _two_band_names()
    row = row_to_positional_dict(_two_band_values(), names)
    row["Key"] = "hacked"
    assert cell_at(row, names, 0) == "k1"  # positional wins when full __i* present

    set_cell(row, names, 0, "ok")
    assert row[pos_key(0)] == "ok"
    assert row["Key"] == "ok"
    assert cell_at(row, names, 0) == "ok"


def test_unique_column_table_unchanged_with_code_definition():
    columns = ["State", "Leaf1", "Leaf2"]
    rows = [row_to_positional_dict(["Delhi", 1, 2], columns)]
    classifications = {
        "State": [{"code": "07", "value": "Delhi", "definition": "NCT"}],
    }
    new_cols, new_rows = append_code_definition_columns(columns, rows, classifications)
    assert "LGD codes" in new_cols or any("code" in c.lower() for c in new_cols)
    assert iter_row_values(new_rows[0], columns)[:3] == ["Delhi", 1, 2]


def test_enrichment_once_on_repeated_leaf_grid_with_district():
    names = _two_band_names() + ["District"]
    values = _two_band_values() + ["West"]
    row = row_to_positional_dict(values, names)
    classifications = {
        "District": [{"code": "80", "value": "West", "definition": "West district"}],
    }
    new_cols, new_rows = append_code_definition_columns(names, [row], classifications)
    assert len([c for c in new_cols if c not in names]) == 2
    assert iter_row_values(new_rows[0], names) == values


def test_classifications_skip_duplicated_leaves_keep_unique_region():
    names = [
        "Region",
        "Leaf1",
        "Leaf2",
        "Leaf1",
        "Leaf2",
    ]
    rows = [
        row_to_positional_dict(["North", 1, 2, 3, 4], names),
        row_to_positional_dict(["South", 5, 6, 7, 8], names),
        row_to_positional_dict(["East", 9, 10, 11, 12], names),
        row_to_positional_dict(["West", 13, 14, 15, 16], names),
    ]
    cls = _classifications_from_table_data([{"columns": names, "rows": rows}])
    assert "Region" in cls
    assert "Leaf1" not in cls


def test_public_row_view_hides_positional_keys():
    names = _two_band_names()
    row = row_to_positional_dict(_two_band_values(), names)
    view = public_row_view(row, names)
    assert "cells" in view
    assert view["cells"][1] == 10
    assert view["cells"][4] == 4.1
    assert not any(str(k).startswith("__i") for k in view)
    assert view["Key"] == "k1"


def test_stub_index_row_detection():
    assert _is_stub_index_row([1, 2, 3, 4], 4) is True
    assert _is_stub_index_row([1, 2, 3], 4) is False
    assert _is_stub_index_row(["a", 2, 3, 4], 4) is False


def test_legacy_rebuild_skips_stub_and_restores_values():
    names = _two_band_names()
    schema = _two_band_measure_columns()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Key", "Band A", "", "", "Band B", "", ""])
    ws.append(["", "Leaf1", "Leaf2", "Leaf3", "Leaf1", "Leaf2", "Leaf3"])
    ws.append([1, 2, 3, 4, 5, 6, 7])
    ws.append(_two_band_values())
    buf = BytesIO()
    wb.save(buf)
    xlsx = buf.getvalue()

    collapsed = {"Key": "k1", "Leaf1": 4.1, "Leaf2": 5.0, "Leaf3": 4.6}
    rebuilt = _rebuild_rows_from_source_excel_positional(xlsx, schema, [collapsed])
    assert rebuilt is not None
    assert len(rebuilt) == 1
    assert iter_row_values(rebuilt[0], names) == _two_band_values()


def test_legacy_rebuild_width_mismatch_falls_back():
    schema = _two_band_measure_columns()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["only", "two"])
    ws.append([1, 2])
    buf = BytesIO()
    wb.save(buf)
    assert (
        _rebuild_rows_from_source_excel_positional(
            buf.getvalue(), schema, [{"Key": "x"}]
        )
        is None
    )


def test_legacy_rebuild_row_count_mismatch_falls_back():
    schema = _two_band_measure_columns()
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["Key", "a", "b", "c", "d", "e", "f"])
    ws.append(["", "Leaf1", "Leaf2", "Leaf3", "Leaf1", "Leaf2", "Leaf3"])
    ws.append(_two_band_values())
    buf = BytesIO()
    wb.save(buf)
    stored = [{"Key": f"r{i}", "Leaf1": 1} for i in range(20)]
    assert (
        _rebuild_rows_from_source_excel_positional(buf.getvalue(), schema, stored)
        is None
    )
