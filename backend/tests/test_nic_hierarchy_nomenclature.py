"""Acceptance tests for NIC hierarchy nomenclature + null-safe import."""
from __future__ import annotations

import csv
import json
import os
from unittest import mock

import pytest

from app.services.classification.code_text import raw_code_text, raw_title_text
from app.services.classification.hierarchy_engine import HierarchyNode
from app.services.classification.import_validation import validate_import
from app.services.classification.standard_config import NIC_2008, NIC_2025, NCO_2015
from app.services.standards.classification_standards import (
    parse_concordance_csv,
    replace_standard_content,
)

DATA = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")


def _read_concord(name: str) -> bytes:
    path = os.path.join(DATA, name)
    if not os.path.isfile(path):
        pytest.skip(f"missing {path}")
    with open(path, "rb") as f:
        return f.read()


def test_raw_code_text_rejects_nullish_and_keeps_strings():
    assert raw_code_text(None) is None
    assert raw_code_text("nan") is None
    assert raw_code_text("None") is None
    assert raw_code_text(float("nan")) is None
    assert raw_code_text(11.0) == "11"
    assert raw_code_text("01111") == "01111"
    assert raw_title_text("nan") is None
    assert raw_title_text("Growing of wheat") == "Growing of wheat"


def test_parse_nic_native_headers_map_to_storage_slots():
    csv_text = (
        "Section_Code,Section_Title,Division_Code,Division_Title,"
        "Group_Code,Group_Title,Class_Code,Class_Title,"
        "Sub_Class_Code,Sub_Class_Title\n"
        'A,Agri,01,Crop,011,Non-perennial,0111,Cereals,01111,Growing of wheat\n'
        'A,Agri,01,Crop,011,Non-perennial,0111,Cereals,,\n'  # skipped: empty leaf
    )
    rows = parse_concordance_csv(csv_text)
    assert len(rows) == 1
    code, title, div_c, div_t, sub_c, sub_t, grp_c, grp_t, fam_c, fam_t, _qp = rows[0]
    assert code == "01111"
    assert title == "Growing of wheat"
    assert div_c == "A" and div_t == "Agri"  # section → division_*
    assert sub_c == "01" and sub_t == "Crop"  # division → subdivision_*
    assert grp_c == "011"
    assert fam_c == "0111" and fam_t == "Cereals"  # class → family_*


def test_parse_rejects_literal_none_nan_codes():
    csv_text = (
        "Section_Code,Section_Title,Division_Code,Division_Title,"
        "Group_Code,Group_Title,Class_Code,Class_Title,"
        "Sub_Class_Code,Sub_Class_Title\n"
        "A,Agri,01,Crop,011,G,0111,C,None,Bad\n"
        "A,Agri,01,Crop,011,G,0111,C,nan,Bad2\n"
        "A,Agri,01,Crop,011,G,0111,C,01112,Ok\n"
    )
    rows = parse_concordance_csv(csv_text)
    assert len(rows) == 1
    assert rows[0][0] == "01112"
    joined = " ".join(str(c) for row in rows for c in row)
    assert "None" not in joined
    assert "nan" not in joined.lower()


def test_bundled_nic_2008_subclass_width_five():
    raw = _read_concord("nic_2008_concordance.csv")
    rows = parse_concordance_csv(raw)
    assert rows
    for code, *_ in rows:
        assert isinstance(code, str)
        assert code.isdigit() and len(code) == 5, code
        assert NIC_2008.validate_code("subclass", code)


def test_bundled_nic_2025_subclass_width_six():
    raw = _read_concord("nic_2025_concordance.csv")
    rows = parse_concordance_csv(raw)
    assert rows
    for code, *_ in rows:
        assert isinstance(code, str)
        assert code.isdigit() and len(code) == 6, code
        assert NIC_2025.validate_code("subclass", code)


def test_bundled_nic_leading_zeros_survive_parse():
    raw = _read_concord("nic_2008_concordance.csv")
    rows = parse_concordance_csv(raw)
    zeros = [r for r in rows if r[0].startswith("0")]
    assert zeros, "expected zero-padded subclass codes"
    assert all(r[0][0] == "0" for r in zeros)


def test_hierarchy_integrity_bundled_nic():
    for cfg in (NIC_2008, NIC_2025):
        concord = os.path.join(DATA, cfg.concordance_filename)
        nodes_path = os.path.join(DATA, cfg.hierarchy_nodes_filename)
        if not os.path.isfile(concord) or not os.path.isfile(nodes_path):
            pytest.skip(f"bundled {cfg.id} missing")
        with open(concord, "rb") as f:
            leaf_tuples = parse_concordance_csv(f.read())
        leaf_rows = [{"code": t[0], "title": t[1]} for t in leaf_tuples]
        with open(nodes_path, encoding="utf-8") as f:
            raw_nodes = json.load(f)
        nodes = [
            HierarchyNode(
                standard_id=cfg.id,
                code=str(n["code"]),
                level=str(n["level"]),
                title=str(n.get("title") or ""),
                parent_code=str(n["parent_code"]) if n.get("parent_code") else None,
                parent_level=str(n["parent_level"]) if n.get("parent_level") else None,
            )
            for n in raw_nodes
        ]
        report = validate_import(config=cfg, leaf_rows=leaf_rows, nodes=nodes)
        assert report.structural_ok, report.to_dict()
        assert not report.missing_parent_nodes
        # Preceding-level parents for every non-root node.
        level_index = {lv: i for i, lv in enumerate(cfg.levels)}
        for n in nodes:
            if n.level == cfg.levels[0]:
                assert not n.parent_code and not n.parent_level
            else:
                assert n.parent_level == cfg.levels[level_index[n.level] - 1]


def test_conflicting_parent_is_structural_error():
    nodes = [
        HierarchyNode("nic_2008", "A", "section", "Agri"),
        HierarchyNode("nic_2008", "01", "division", "Crop", "A", "section"),
        HierarchyNode("nic_2008", "01", "division", "Crop", "B", "section"),
    ]
    leaves = [{"code": "01111", "title": "Wheat"}]
    # Need full chain for leaf — add stubs so conflict is what we assert on.
    nodes.extend([
        HierarchyNode("nic_2008", "011", "group", "G", "01", "division"),
        HierarchyNode("nic_2008", "0111", "class", "C", "011", "group"),
        HierarchyNode("nic_2008", "01111", "subclass", "Wheat", "0111", "class"),
    ])
    report = validate_import(config=NIC_2008, leaf_rows=leaves, nodes=nodes)
    assert not report.structural_ok
    assert any("Conflicting parents" in e for e in report.structural_errors)


def test_replace_standard_content_idempotent_no_stale_dupes():
    """Simulated DB: second replace leaves exactly the new leaf set."""
    csv_v1 = (
        "Section_Code,Section_Title,Division_Code,Division_Title,"
        "Group_Code,Group_Title,Class_Code,Class_Title,"
        "Sub_Class_Code,Sub_Class_Title\n"
        "A,Agri,01,Crop,011,G,0111,C,01111,Wheat\n"
        "A,Agri,01,Crop,011,G,0111,C,01112,Rice\n"
    ).encode()
    csv_v2 = (
        "Section_Code,Section_Title,Division_Code,Division_Title,"
        "Group_Code,Group_Title,Class_Code,Class_Title,"
        "Sub_Class_Code,Sub_Class_Title\n"
        "A,Agri,01,Crop,011,G,0111,C,01111,Wheat\n"
    ).encode()

    nodes = [
        HierarchyNode("nic_2008", "A", "section", "Agri"),
        HierarchyNode("nic_2008", "01", "division", "Crop", "A", "section"),
        HierarchyNode("nic_2008", "011", "group", "G", "01", "division"),
        HierarchyNode("nic_2008", "0111", "class", "C", "011", "group"),
        HierarchyNode("nic_2008", "01111", "subclass", "Wheat", "0111", "class"),
        HierarchyNode("nic_2008", "01112", "subclass", "Rice", "0111", "class"),
    ]
    nodes_v2 = [n for n in nodes if n.code != "01112"]

    deleted_codes: list[int] = []
    inserted: list[list] = []
    deleted_nodes: list[int] = []

    class FakeCursor:
        def __init__(self):
            self._last = None

        def execute(self, sql, params=None):
            sql_l = " ".join(sql.lower().split())
            if "from classification_standards where id" in sql_l:
                self._last = {
                    "id": 7,
                    "name": "NIC 2008",
                    "is_selected": False,
                    "config_key": "nic_2008",
                }
            elif "delete from classification_standard_codes" in sql_l:
                deleted_codes.append(params[0])
                self._last = None
            elif "delete from classification_standard_hierarchy_nodes" in sql_l:
                deleted_nodes.append(params[0])
                self._last = None
            elif sql_l.startswith("update classification_standards"):
                self._last = {
                    "id": 7,
                    "name": "NIC 2008",
                    "description": None,
                    "original_filename": None,
                    "row_count": params[0],
                    "is_selected": False,
                    "uploaded_by": "system",
                    "created_at": None,
                    "config_key": "nic_2008",
                    "validation_report": params[1],
                    "activation_blocked": params[2],
                }
            else:
                self._last = None

        def fetchone(self):
            return self._last

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    class FakeConn:
        def cursor(self, cursor_factory=None):
            return FakeCursor()

        def commit(self):
            return None

    def fake_execute_values(cur, sql, seq, page_size=500):
        inserted.append(list(seq))

    conn = FakeConn()
    with mock.patch(
        "app.services.standards.classification_standards.psycopg2.extras.execute_values",
        fake_execute_values,
    ):
        # First replace with 2 leaves
        out1 = replace_standard_content(
            conn, 7, csv_bytes=csv_v1, config_key="nic_2008", hierarchy_nodes=nodes
        )
        # Second replace drops obsolete leaf
        out2 = replace_standard_content(
            conn, 7, csv_bytes=csv_v2, config_key="nic_2008", hierarchy_nodes=nodes_v2
        )

    assert deleted_codes == [7, 7]
    assert deleted_nodes == [7, 7]
    # execute_values order per replace: leaf codes, then hierarchy nodes.
    code_batches = [b for b in inserted if b and len(b[0]) == 12]  # standard_id + 11 cols
    assert len(code_batches[0]) == 2
    assert len(code_batches[1]) == 1
    assert code_batches[1][0][1] == "01111"  # standard_id, code, ...
    assert out1["row_count"] == 2
    assert out2["row_count"] == 1
    assert out2.get("replaced") is True


def test_apply_canonical_levels_remaps_nic_slots_not_scores():
    from app.services.classification.nco_matching import apply_canonical_levels_to_match
    from app.services.classification.standard_config import NIC_2025

    payload = {
        "code": "011101",
        "title": "Growing of wheat",
        "level": "occupation",
        "score": 0.42,
        "status": "needs_review",
        "alternatives": [
            {"code": "0111", "title": "Cereals", "level": "family", "score": 0.3},
            {"code": "01", "title": "Crop", "level": "subdivision", "score": 0.2},
            {"code": "A", "title": "Agri", "level": "division", "score": 0.1},
        ],
        "candidates": [
            {"code": "011101", "level": "occupation", "score": 0.42},
        ],
        "_dump_suggestions": [
            {"rank": 1, "code": "011101", "level": "occupation", "score": 0.42},
            {"rank": 2, "code": "0111", "level": "family", "score": 0.3},
        ],
    }
    out = apply_canonical_levels_to_match(payload, NIC_2025)
    assert out["level"] == "subclass"
    assert out["score"] == 0.42
    assert out["status"] == "needs_review"
    assert out["alternatives"][0]["level"] == "class"
    assert out["alternatives"][1]["level"] == "division"
    # Digit "division" code stays NIC division; letter would become section.
    assert out["alternatives"][2]["level"] == "section"
    assert out["candidates"][0]["level"] == "subclass"
    assert out["_dump_suggestions"][0]["level"] == "subclass"
    assert out["_dump_suggestions"][1]["level"] == "class"
    # Scores untouched.
    assert out["alternatives"][0]["score"] == 0.3

    # Already-canonical NIC division must not be rewritten to section.
    kept = apply_canonical_levels_to_match(
        {"code": "01", "level": "division", "title": "Crop"},
        NIC_2025,
    )
    assert kept["level"] == "division"


def test_apply_canonical_levels_leaves_nco_unchanged():
    from app.services.classification.nco_matching import apply_canonical_levels_to_match
    from app.services.classification.standard_config import NCO_2015

    payload = {
        "code": "1111.0100",
        "level": "occupation",
        "alternatives": [{"code": "1111", "level": "family"}],
    }
    out = apply_canonical_levels_to_match(payload, NCO_2015)
    assert out["level"] == "occupation"
    assert out["alternatives"][0]["level"] == "family"


def test_nco_parse_legacy_headers_unchanged():
    csv_text = (
        "Division_Code,Division_Title,SubDivision_Code,SubDivision_Title,"
        "Group_Code,Group_Title,Family_Code,Family_Title,"
        "NCO_2015_Code,Occupation_Title,QP_NOS_Reference\n"
        "1,Managers,11,Chief,111,Legislators,1111,Legislators,"
        "1111.0100,Member of Parliament,\n"
    )
    rows = parse_concordance_csv(csv_text)
    assert len(rows) == 1
    assert rows[0][0] == "1111.0100"
    assert rows[0][2] == "1"  # division stays division for NCO
    assert rows[0][8] == "1111"  # family


def test_nic_native_headers_take_precedence_over_legacy_aliases():
    # Both Sub_Class_* and NIC_2008_Code present — Sub_Class wins via nic_native path.
    csv_text = (
        "Section_Code,Section_Title,Division_Code,Division_Title,"
        "Group_Code,Group_Title,Class_Code,Class_Title,"
        "Sub_Class_Code,Sub_Class_Title,NIC_2008_Code,Occupation_Title\n"
        "A,Agri,01,Crop,011,G,0111,C,01111,From Sub Class,99999,From Legacy\n"
    )
    rows = parse_concordance_csv(csv_text)
    assert rows[0][0] == "01111"
    assert rows[0][1] == "From Sub Class"
