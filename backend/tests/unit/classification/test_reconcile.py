"""A.4 reconcile: edited table values vs stored classification lists."""
from __future__ import annotations

import copy

import pytest

from app.db.repositories.datasets import _build_classifications, _union_value_lists
from app.services.classification.classifications import (
    _classifications_from_table_data,
    _normalize_code_entry,
)
from app.services.classification.origin_migration import tag_group_origins
from app.services.classification.reconcile import (
    carry_origin_on_save,
    reconcile_classification_column,
    reconcile_classifications,
    value_key,
)

JOINED = (
    "Metal products and Parts, Machinery & Transport, "
    "Equipment-Machine tools including Eletrical appliances"
)


def _stub_probe(monkeypatch):
    """Keep the matcher out of these tests (labels are free text)."""
    from app.services.classification import classifications as cls

    monkeypatch.setattr(
        cls,
        "_probe_column_values",
        lambda values: {"matchable": True, "suggest_candidates": [{"standard_id": "nic_2008"}]},
    )


def _values(entries):
    return [e["value"] for e in entries]


def _by_value(entries):
    return {value_key(e["value"]): e for e in entries}


# --- column-level rules ---------------------------------------------------

def test_unchanged_value_keeps_steward_code_and_definition():
    stored = [{"code": "25", "value": "Metal products", "definition": "Div 25", "origin": "table", "confirmed": True}]
    out, log = reconcile_classification_column("Description", ["Metal products"], stored)
    assert out == [{"code": "25", "value": "Metal products", "definition": "Div 25", "origin": "table", "confirmed": True}]
    assert log == []


def test_matching_is_case_and_space_insensitive():
    stored = [{"code": "25", "value": "Metal  Products", "definition": None, "origin": "table"}]
    out, _ = reconcile_classification_column("D", ["metal products"], stored)
    assert out[0]["code"] == "25"


def test_modified_value_is_new_uncoded_and_old_logged():
    stored = [{"code": "28", "value": "Machinery & Transport", "definition": "x", "origin": "table"}]
    out, log = reconcile_classification_column("D", ["Machinery and Transport"], stored)
    assert out == [{"code": "", "value": "Machinery and Transport", "definition": None, "origin": "table"}]
    assert log == [{"column": "D", "value": "Machinery & Transport", "code": "28", "action": "dropped"}]


def test_removed_table_value_dropped_and_logged():
    stored = [
        {"code": "1", "value": "A", "definition": None, "origin": "table"},
        {"code": "2", "value": "B", "definition": None, "origin": "table"},
    ]
    out, log = reconcile_classification_column("D", ["A"], stored)
    assert _values(out) == ["A"]
    assert [e["value"] for e in log] == ["B"]


def test_value_removed_from_one_table_but_in_another_is_kept():
    per_table = [
        _classifications_from_table_data([{"columns": ["D"], "rows": [{"D": "A"}, {"D": "B"}]}]),
        _classifications_from_table_data([{"columns": ["D"], "rows": [{"D": "C"}, {"D": "D"}]}]),
        _classifications_from_table_data([{"columns": ["D"], "rows": [{"D": "B"}, {"D": "E"}]}]),
    ]
    derived = _union_value_lists(per_table)
    stored = {"D": [{"code": "2", "value": "B", "definition": None, "origin": "table"}]}
    out, log = reconcile_classifications(derived, stored)
    assert _by_value(out["D"])["b"]["code"] == "2"
    assert log == []


def test_workbook_list_unchanged_by_table_edits():
    workbook_entries = [
        {"code": "01", "value": "Agriculture", "definition": "d", "origin": "workbook"},
        {"code": "02", "value": "Mining", "definition": "d", "origin": "workbook"},
    ]
    stored = {"Sector": workbook_entries}
    derived = {"Sector": [{"code": "", "value": "Agriculture", "definition": None}, {"code": "", "value": "New", "definition": None}]}
    out, log = reconcile_classifications(derived, stored)
    assert out["Sector"] == workbook_entries
    assert log == []


def test_steward_entry_absent_is_kept_and_flagged():
    stored = [{"code": "32", "value": "Other manufacturing", "definition": "d", "origin": "steward"}]
    out, log = reconcile_classification_column("D", ["Metal products"], stored)
    assert out[1] == {"code": "32", "value": "Other manufacturing", "definition": "d", "origin": "steward", "in_current_data": False}
    assert log == []


def test_untagged_entries_never_deleted_before_migration():
    stored = [{"code": "9", "value": "Gone", "definition": None}]
    out, log = reconcile_classification_column("D", ["Present"], stored)
    kept = _by_value(out)["gone"]
    assert kept["origin"] == "legacy_unknown" and kept["in_current_data"] is False
    assert log == []


def test_column_state_kept_while_column_exists_and_dropped_when_gone():
    stored = {
        "Keep": [{"code": "1", "value": "A", "definition": None, "origin": "table"}],
        "Gone": [{"code": "2", "value": "Z", "definition": None, "origin": "table"}],
    }
    derived = {"Keep": [{"code": "", "value": "A", "definition": None}]}
    out, log = reconcile_classifications(derived, stored)
    assert "Keep" in out and out["Keep"][0]["code"] == "1"
    assert "Gone" not in out
    assert log == [{"column": "Gone", "value": "Z", "code": "2", "action": "dropped"}]


def test_reconcile_is_idempotent():
    stored = {
        "D": [
            {"code": "25", "value": "Metal products", "definition": None, "origin": "table"},
            {"code": "32", "value": "Other manufacturing", "definition": "d", "origin": "steward"},
        ]
    }
    derived = {"D": [{"value": "Metal products"}, {"value": "New"}]}
    once, _ = reconcile_classifications(derived, stored)
    twice, log = reconcile_classifications(derived, once)
    assert twice == once
    assert log == []


# --- push path (same builder push_to_catalogue uses) -------------------------

COLS = ["Description", "Units"]


def _dict_rows(rows):
    """Rows as push normalises them (positional → column-keyed dicts)."""
    return [dict(zip(COLS, r)) for r in rows]


def _push_lists(rows, stored, workbook=None):
    table = {"columns": COLS, "rows": _dict_rows(rows)}
    derived = _union_value_lists([_classifications_from_table_data([table])])
    return _build_classifications(derived, {}, workbook or {}, stored)


def test_first_push_without_stored_lists_matches_today(monkeypatch):
    _stub_probe(monkeypatch)
    rows = [["Metal products", "10"], ["Food products", "7"]]
    from app.services.classification.classifications import (
        _filter_classification_dict,
        _merge_real_classifications,
    )

    table = {"columns": COLS, "rows": _dict_rows(rows)}
    today = _filter_classification_dict(
        _merge_real_classifications(_classifications_from_table_data([table]), _merge_real_classifications({}, None))
    )
    out, log = _push_lists(rows, None)
    assert log == []
    strip = lambda d: {k: [{kk: vv for kk, vv in e.items() if kk != "origin"} for e in v] for k, v in d.items()}
    assert strip(out) == today
    assert all(e["origin"] == "table" for e in out["Description"])


def test_repush_lists_joined_label_not_fragments(monkeypatch):
    _stub_probe(monkeypatch)
    stored = {
        "Description": [
            {"code": "", "value": "Metal products and Parts", "definition": None, "origin": "table"},
            {"code": "", "value": "Machinery & Transport", "definition": None, "origin": "table"},
            {"code": "", "value": "Food products", "definition": None, "origin": "table"},
        ]
    }
    out, log = _push_lists([[JOINED, "10"], ["Food products", "7"]], stored)
    values = _values(out["Description"])
    assert JOINED in values
    assert "Metal products and Parts" not in values
    assert "Machinery & Transport" not in values
    assert {e["value"] for e in log} == {"Metal products and Parts", "Machinery & Transport"}


def test_steward_origin_preserved_end_to_end_through_push(monkeypatch):
    _stub_probe(monkeypatch)
    workbook = {"Sector": [{"code": "01", "value": "Agriculture", "definition": "d"}, {"code": "02", "value": "Mining", "definition": "d"}]}
    stored = {
        "Description": [
            {"code": "25", "value": "Metal products", "definition": None, "origin": "table"},
            {"code": "28", "value": "Machinery & Transport", "definition": None, "origin": "table"},
            {"code": "32", "value": "Other manufacturing", "definition": "Div 32", "origin": "steward"},
        ],
        "Sector": [dict(e, origin="workbook") for e in workbook["Sector"]],
    }
    rows = [["Metal products", "10"], [JOINED, "4"]]
    out, log = _push_lists(rows, stored, workbook)
    desc = _by_value(out["Description"])
    assert desc["metal products"]["code"] == "25"
    assert "machinery & transport" not in desc
    assert log == [{"column": "Description", "value": "Machinery & Transport", "code": "28", "action": "dropped"}]
    joined = desc[value_key(JOINED)]
    assert joined["code"] == "" and joined["origin"] == "table"
    other = desc["other manufacturing"]
    assert other == {"code": "32", "value": "Other manufacturing", "definition": "Div 32", "origin": "steward", "in_current_data": False}
    assert [e["code"] for e in out["Sector"]] == ["01", "02"]
    assert all(e["origin"] == "workbook" for e in out["Sector"])

    again, log2 = _push_lists(rows, out, workbook)
    assert again == out and log2 == []
    assert _values(again["Description"]).count("Other manufacturing") == 1

    later, _ = _push_lists(rows + [["Other manufacturing", "2"]], again, workbook)
    later_desc = [e for e in later["Description"] if e["value"] == "Other manufacturing"]
    assert len(later_desc) == 1
    assert later_desc[0]["origin"] == "steward" and later_desc[0]["code"] == "32"
    assert later_desc[0]["in_current_data"] is True


# --- Classify save keeps origins -------------------------------------------

def test_normalize_code_entry_passes_origin_through():
    entry = _normalize_code_entry({"code": "1", "value": "A", "definition": None, "origin": "steward", "in_current_data": False})
    assert entry["origin"] == "steward" and entry["in_current_data"] is False
    plain = _normalize_code_entry({"code": "1", "value": "A", "definition": None})
    assert plain == {"code": "1", "value": "A", "definition": None}


def test_normalize_code_entry_passes_suggest_standard_through():
    entry = _normalize_code_entry({
        "code": "2111.0100",
        "value": "Physicist",
        "definition": "Physicist, General",
        "suggest_standard": "nco_2015",
    })
    assert entry["suggest_standard"] == "nco_2015"
    saved = carry_origin_on_save(
        [{"code": "", "value": "Physicist", "definition": None, "origin": "table"}],
        [{"code": "2111.0100", "value": "Physicist", "definition": "Physicist, General",
          "suggest_standard": "nco_2015"}],
    )
    assert saved[0]["suggest_standard"] == "nco_2015"
    assert saved[0]["origin"] == "table"


def test_classify_save_carries_origin_and_tags_new_values_steward():
    stored = [{"code": "", "value": "A", "definition": None, "origin": "table"}]
    incoming = [
        {"code": "1", "value": "A", "definition": "def"},
        {"code": "2", "value": "Added by steward", "definition": None},
    ]
    out = carry_origin_on_save(stored, incoming)
    assert out[0]["origin"] == "table" and out[0]["code"] == "1"
    assert out[1]["origin"] == "steward"
    assert carry_origin_on_save(None, incoming) == incoming


# --- origin migration --------------------------------------------------------

def test_migration_workbook_by_value_not_column_name():
    cls = {"Sector": [{"code": "01", "value": "Agriculture", "definition": None}]}
    workbook = {"Sector": [{"code": "01", "value": "agriculture"}]}
    data = {"Sector": {"agriculture"}}
    tagged, report = tag_group_origins(cls, workbook, data)
    assert tagged["Sector"][0]["origin"] == "workbook"
    assert report["counts"]["workbook"] == 1


def test_migration_missing_workbook_gives_legacy_unknown_and_keeps_entries():
    cls = {"D": [{"code": "1", "value": "Present"}, {"code": "2", "value": "Absent"}]}
    tagged, report = tag_group_origins(cls, None, {"D": {"present"}})
    origins = {e["value"]: e["origin"] for e in tagged["D"]}
    assert origins == {"Present": "table", "Absent": "legacy_unknown"}
    assert len(tagged["D"]) == 2
    assert report["legacy_unknown"] == [{"column": "D", "value": "Absent", "code": "2"}]
    assert report["workbook_source"] is False


def test_migration_rerun_is_noop_and_never_overwrites_tags():
    cls = {"D": [{"code": "1", "value": "X", "origin": "steward"}, {"code": "2", "value": "Y"}]}
    once, r1 = tag_group_origins(cls, None, {"D": {"y"}})
    assert once["D"][0]["origin"] == "steward" and once["D"][1]["origin"] == "table"
    twice, r2 = tag_group_origins(once, None, {"D": {"y"}})
    assert twice == once and r2["changed"] is False


def test_migration_dry_run_writes_nothing():
    from app.services.classification.origin_migration import run_origin_migration

    class _Result:
        def __init__(self, rows):
            self._rows = rows

        def fetchall(self):
            return self._rows

    class _Session:
        def __init__(self):
            self.updates = []

        def execute(self, stmt, params=None):
            sql = str(stmt)
            if sql.strip().startswith("UPDATE"):
                self.updates.append(params)
                return _Result([])
            return _Result([("g1", None, {"D": [{"code": "1", "value": "Y"}]})])

    session = _Session()
    report = run_origin_migration(
        session, dry_run=True, workbook_loader=lambda f: None, data_loader=lambda s, m: {"D": {"y"}}
    )
    assert session.updates == []
    assert report["groups"]["g1"]["counts"]["table"] == 1
    applied = run_origin_migration(
        session, dry_run=False, workbook_loader=lambda f: None, data_loader=lambda s, m: {"D": {"y"}}
    )
    assert len(session.updates) == 1
    assert applied["groups"]["g1"] == report["groups"]["g1"]


def test_save_without_stored_list_tags_from_linked_data():
    """Classify showed a list rebuilt from the data: data values are table, additions steward."""
    linked = [{"code": "", "value": "Metal products"}, {"code": "", "value": "Textiles", "origin": "table"}]
    incoming = [
        {"code": "C1", "value": "metal  PRODUCTS"},
        {"code": "C2", "value": "Textiles"},
        {"code": "C9", "value": "Handicrafts"},
    ]
    out = carry_origin_on_save(linked, incoming, linked)
    assert [e["origin"] for e in out] == ["table", "table", "steward"]
    assert [e["code"] for e in out] == ["C1", "C2", "C9"]


def test_save_without_any_data_values_leaves_entries_untagged():
    incoming = [{"code": "C1", "value": "A"}]
    assert carry_origin_on_save([], incoming, None) == incoming
