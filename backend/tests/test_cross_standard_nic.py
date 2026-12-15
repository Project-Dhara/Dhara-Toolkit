"""Cross-standard selectable workflow: NIC-2008 ↔ NIC-2025 ↔ NCO-2015."""
from __future__ import annotations

import csv
import json
import os

import pytest

from app.services.classification import nco_matching as matching
from app.services.classification.hierarchy_engine import HierarchyNode, build_registry
from app.services.classification.import_validation import validate_import
from app.services.classification.residual_profiles import (
    get_residual_profile,
    is_aggregate_label,
    is_residual_input_label,
)
from app.services.classification.standard_config import NIC_2008, NIC_2025, NCO_2015
from app.services.catalogue.group_export import _active_classification_headers, _is_industry_column

DATA = os.path.join(os.path.dirname(os.path.dirname(__file__)), "data")


def _load_nic(config):
    concord = os.path.join(DATA, config.concordance_filename)
    nodes_path = os.path.join(DATA, config.hierarchy_nodes_filename)
    if not os.path.isfile(concord) or not os.path.isfile(nodes_path):
        pytest.skip(f"bundled {config.id} data missing")
    with open(concord, encoding="utf-8-sig", newline="") as f:
        leaves = list(csv.DictReader(f))
    with open(nodes_path, encoding="utf-8") as f:
        raw_nodes = json.load(f)
    nodes = [
        HierarchyNode(
            standard_id=config.id,
            code=str(n["code"]),
            level=str(n["level"]),
            title=str(n.get("title") or ""),
            parent_code=str(n["parent_code"]) if n.get("parent_code") else None,
            parent_level=str(n["parent_level"]) if n.get("parent_level") else None,
        )
        for n in raw_nodes
    ]
    # NIC-native headers map into NCO-shaped storage slots.
    rows = []
    for r in leaves:
        nic_native = bool(r.get("Section_Code") and r.get("Sub_Class_Code"))
        if nic_native:
            code = r.get("Sub_Class_Code") or ""
            title = r.get("Sub_Class_Title") or r.get("Industry_Title") or ""
            rows.append({
                "nco_code": code,
                "occupation_title": title,
                "division_code": r.get("Section_Code") or "",
                "division_title": r.get("Section_Title") or "",
                "subdivision_code": r.get("Division_Code") or "",
                "subdivision_title": r.get("Division_Title") or "",
                "group_code": r.get("Group_Code") or "",
                "group_title": r.get("Group_Title") or "",
                "family_code": r.get("Class_Code") or "",
                "family_title": r.get("Class_Title") or "",
            })
        else:
            leaf_code_col = {
                "nic_2008": "NIC_2008_Code",
                "nic_2025": "NIC_2025_Code",
            }.get(config.id, "NCO_2015_Code")
            code = (
                r.get(leaf_code_col)
                or r.get("NIC_2008_Code")
                or r.get("NIC_2025_Code")
                or r.get("NCO_2015_Code")
                or ""
            )
            title = r.get("Occupation_Title") or r.get("Industry_Title") or ""
            rows.append({
                "nco_code": code,
                "occupation_title": title,
                "division_code": r["Division_Code"],
                "division_title": r["Division_Title"],
                "subdivision_code": r["SubDivision_Code"],
                "subdivision_title": r["SubDivision_Title"],
                "group_code": r["Group_Code"],
                "group_title": r["Group_Title"],
                "family_code": r["Family_Code"],
                "family_title": r["Family_Title"],
            })
    return rows, nodes


def _activate(config, rows, nodes):
    matching.clear_codes_cache()
    matching.set_active_config_key(config.id)
    matching._CODES_CACHE = rows  # noqa: SLF001 — test inject
    matching._HIERARCHY_REGISTRY = build_registry(nodes, config, standard_id=config.id)


def test_import_validation_persists_count_warning_without_blocking():
    rows, nodes = _load_nic(NIC_2008)
    leaf_rows = [{"code": r["nco_code"], "title": r["occupation_title"]} for r in rows]
    report = validate_import(config=NIC_2008, leaf_rows=leaf_rows, nodes=nodes)
    assert report.structural_ok
    assert not report.activation_blocked
    assert report.source_count_discrepancy is not None
    assert report.source_count_discrepancy["extracted"] == report.unique_leaf_codes


def test_growing_of_wheat_across_nic_years_then_nco():
    # --- NIC 2008 ---
    rows08, nodes08 = _load_nic(NIC_2008)
    _activate(NIC_2008, rows08, nodes08)
    wheat08 = next(r for r in rows08 if "growing of wheat" in r["occupation_title"].lower())
    assert len(wheat08["nco_code"]) == 5
    result08 = matching.validate_and_rebuild_hierarchy(
        {
            "code": wheat08["nco_code"],
            "level": "subclass",
            "title": wheat08["occupation_title"],
            "status": "exact_match",
        },
        conn=object(),
    )
    assert result08["standard_id"] == "nic_2008"
    assert result08["code"] == wheat08["nco_code"]
    assert result08["ancestors"][0]["level"] == "section"
    assert result08["ancestors"][0]["code"].isalpha()
    headers08 = _active_classification_headers()
    assert headers08 == ("NIC 2008 codes", "NIC 2008 definition")

    # --- NIC 2025 ---
    rows25, nodes25 = _load_nic(NIC_2025)
    _activate(NIC_2025, rows25, nodes25)
    wheat25 = next(r for r in rows25 if r["occupation_title"].lower() == "growing of wheat")
    assert len(wheat25["nco_code"]) == 6
    result25 = matching.validate_and_rebuild_hierarchy(
        {
            "code": wheat25["nco_code"],
            "level": "subclass",
            "title": wheat25["occupation_title"],
            "status": "exact_match",
        },
        conn=object(),
    )
    assert result25["standard_id"] == "nic_2025"
    assert result25["code"] == wheat25["nco_code"]
    assert result25["code"] != result08["code"]
    assert result25["ancestors"][0]["code"].isalpha()
    assert _active_classification_headers() == ("NIC 2025 codes", "NIC 2025 definition")

    # --- Back to NCO 2015 ---
    matching.clear_codes_cache()
    matching.set_active_config_key(NCO_2015.id)
    assert matching.get_active_config().id == "nco_2015"
    assert _active_classification_headers() == ("NCO 2015 codes", "NCO definition")
    # Residual / aggregate profile restored to occupation domain (not NIC industry)
    nco_prof = get_residual_profile(NCO_2015)
    nic_prof = get_residual_profile(NIC_2025)
    assert is_aggregate_label("all workers", nco_prof)
    assert not is_aggregate_label("all workers", nic_prof)
    assert is_residual_input_label("others", nco_prof)
    assert is_residual_input_label("n.e.c.", nic_prof)
    # Occupation-only aggregate must not fire under NIC
    assert "worker" not in nic_prof.domain_stop_tokens


def test_industry_column_heuristic_and_export():
    assert _is_industry_column("Industry")
    assert _is_industry_column("NIC code")
    assert _is_industry_column("Economic activity")
    assert not _is_industry_column("Occupation")


def test_smoke_match_wheat_under_nic_2025_index():
    rows25, nodes25 = _load_nic(NIC_2025)
    _activate(NIC_2025, rows25, nodes25)
    from app.services.classification.nco_pipeline import build_index, clear_index_cache

    clear_index_cache()
    index = build_index(rows25)
    assert index is not None
    # Exact title path through pipeline helpers
    hit = None
    for doc in index["docs"]:
        if (doc.get("title") or "").lower() == "growing of wheat":
            hit = doc
            break
    assert hit is not None
    assert len(str(hit.get("nco_code") or hit.get("code") or "")) == 6


def test_nic_suggest_returns_canonical_levels_for_parent_and_leaf_titles():
    """Division/class/subclass titles → correct NIC level + standard_id.

    Section letter codes are not valid Suggest matches (NIC deepest/section
    policy); a Section title must not return a letter Section primary.
    """
    rows, nodes = _load_nic(NIC_2008)
    _activate(NIC_2008, rows, nodes)
    section_title = rows[0]["division_title"]
    section_result = matching.match_occupation(
        conn=object(), occupation_text=section_title, extractor=None
    )
    assert section_result is not None, section_title
    assert section_result.get("standard_id") == "nic_2008", section_title
    assert section_result.get("level") != "section", section_title
    section_code = str(section_result.get("code") or "")
    assert not (section_code.isalpha() and len(section_code) == 1), section_title

    cases = [
        (rows[0]["subdivision_title"], "division", 2),
        (rows[0]["family_title"], "class", 4),
        (rows[0]["occupation_title"], "subclass", 5),
    ]
    for title, expect_level, code_len in cases:
        result = matching.match_occupation(
            conn=object(), occupation_text=title, extractor=None
        )
        assert result is not None, title
        assert result.get("standard_id") == "nic_2008", title
        assert result.get("level") == expect_level, (title, result.get("level"))
        code = str(result.get("code") or "")
        assert code.isdigit() and len(code) == code_len


def test_nco_slot_remap_unchanged_for_division_and_occupation():
    """NIC remaps must not leak onto NCO — division/occupation stay NCO levels."""
    concord = os.path.join(DATA, NCO_2015.concordance_filename)
    if not os.path.isfile(concord):
        pytest.skip("bundled NCO concordance missing")
    rows = []
    with open(concord, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            rows.append({
                "nco_code": r["NCO_2015_Code"],
                "occupation_title": r["Occupation_Title"],
                "division_code": r["Division_Code"],
                "division_title": r["Division_Title"],
                "subdivision_code": r["SubDivision_Code"],
                "subdivision_title": r["SubDivision_Title"],
                "group_code": r["Group_Code"],
                "group_title": r["Group_Title"],
                "family_code": r["Family_Code"],
                "family_title": r["Family_Title"],
            })
    matching.clear_codes_cache()
    matching.set_active_config_key(NCO_2015.id)
    matching._CODES_CACHE = rows  # noqa: SLF001
    matching._HIERARCHY_REGISTRY = None

    managers = matching.match_occupation(
        conn=object(), occupation_text="Managers", extractor=None
    )
    assert managers is not None
    assert managers.get("level") == "division"
    assert managers.get("standard_id") == "nco_2015"
    assert str(managers.get("code") or "").isdigit()

    leaf = matching.match_occupation(
        conn=object(),
        occupation_text=rows[0]["occupation_title"],
        extractor=None,
    )
    assert leaf is not None
    assert leaf.get("level") == "occupation"
    assert leaf.get("standard_id") == "nco_2015"
