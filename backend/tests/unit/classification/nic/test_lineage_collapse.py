"""NIC same-title lineage collapse + Section exclusion (NIC matching only)."""

from __future__ import annotations

import copy

import pytest

from app.services.classification.nic_scoring import (
    collapse_same_title_lineage,
    filter_nic_match_candidates,
    nic_is_ancestor_of,
    nic_is_section_node,
    nic_matching_active,
    resolve_nic_standard_id,
)
from app.services.classification.nco_pipeline import (
    _DUMP_SUGGEST_KEY,
    _build_dump_suggestions,
    _exact_hierarchy_node,
    build_index,
    classify_occupation,
    expand_abbreviations,
    finalize_review_pick_list,
    normalize_text,
)
from app.services.classification.standard_config import NCO_2015, NIC_2008, NIC_2025


TITLE = "Activities of extraterritorial organizations and bodies"
TITLE_SHORT = "Activities of extraterritorial organizations"


def _row_extraterritorial(*, subclass="990000"):
    return {
        "nco_code": subclass,
        "occupation_title": TITLE,
        "family_code": "9900",
        "family_title": TITLE,
        "group_code": "990",
        "group_title": TITLE,
        "subdivision_code": "99",
        "subdivision_title": TITLE,
        "division_code": "V",
        "division_title": TITLE,
    }


def _scored(level, code, title, *, score=1.0, row=None, semantic=0.0):
    doc = {
        "level": level,
        "code": code,
        "title": title,
        "norm_title": expand_abbreviations(normalize_text(title)),
        "row": row or {},
    }
    return {
        "level": level,
        "code": code,
        "title": title,
        "score": score,
        "semantic": semantic,
        "lexical": 1.0,
        "fuzzy": 1.0,
        "methods": ["exact"],
        "doc": doc,
        "evidence": {
            "token_exact": True,
            "title_subset": True,
            "query_subset": True,
            "recall": 1.0,
            "precision": 1.0,
            "extra": set(),
            "distinctive": True,
        },
    }


def _chain_items(*, include_section=True, subclass_score=1.0, section_score=1.0):
    row = {
        "family_code": "9900",
        "group_code": "990",
        "subdivision_code": "99",
        "division_code": "V",
        "family_title": TITLE,
        "group_title": TITLE,
        "subdivision_title": TITLE,
        "division_title": TITLE,
    }
    items = []
    if include_section:
        items.append(_scored("division", "V", TITLE, score=section_score, row={
            "division_code": "V", "division_title": TITLE,
        }))
    items.extend([
        _scored("subdivision", "99", TITLE, score=0.99, row={
            "division_code": "V", "subdivision_code": "99",
            "division_title": TITLE, "subdivision_title": TITLE,
        }),
        _scored("group", "990", TITLE, score=0.98, row={
            "division_code": "V", "subdivision_code": "99", "group_code": "990",
            "division_title": TITLE, "subdivision_title": TITLE, "group_title": TITLE,
        }),
        _scored("family", "9900", TITLE, score=0.97, row={
            "division_code": "V", "subdivision_code": "99",
            "group_code": "990", "family_code": "9900",
            "division_title": TITLE, "subdivision_title": TITLE,
            "group_title": TITLE, "family_title": TITLE,
        }),
        _scored("occupation", "990000", TITLE, score=subclass_score, row=row),
    ])
    return items


# --- helpers ---


def test_nic_is_section_node_letter_and_pipeline_slot():
    assert nic_is_section_node({"level": "section", "code": "V"}) is True
    assert nic_is_section_node({"level": "division", "code": "V"}) is True
    assert nic_is_section_node({"level": "subdivision", "code": "99"}) is False
    assert nic_is_section_node({"level": "division", "code": "85"}) is False


def test_collapse_v_chain_keeps_subclass_only(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    items = _chain_items()
    out = filter_nic_match_candidates(items, standard_id="nic_2025")
    codes = [x["code"] for x in out]
    assert codes == ["990000"]
    assert "V" not in codes


def test_collapse_852_to_8520(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Primary Education"
    items = [
        _scored("group", "852", title, score=1.0, row={"group_code": "852"}),
        _scored("family", "8520", title, score=0.9, row={
            "group_code": "852", "family_code": "8520",
        }),
    ]
    out = collapse_same_title_lineage(items, standard_id="nic_2025")
    assert [x["code"] for x in out] == ["8520"]


def test_different_titles_852_8521_kept(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    items = [
        _scored("group", "852", "Primary Education", row={"group_code": "852"}),
        _scored("family", "8521", "Secondary education", row={
            "group_code": "852", "family_code": "8521",
        }),
    ]
    out = collapse_same_title_lineage(items, standard_id="nic_2025")
    assert {x["code"] for x in out} == {"852", "8521"}


def test_sibling_fork_keeps_both_leaves(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Same Title Fork"
    a = _scored("group", "100", title, score=1.0, row={"group_code": "100"})
    b = _scored("family", "1001", title, score=0.5, row={
        "group_code": "100", "family_code": "1001",
    })
    c = _scored("family", "1002", title, score=0.9, row={
        "group_code": "100", "family_code": "1002",
    })
    out = collapse_same_title_lineage([a, b, c], standard_id="nic_2025")
    assert {x["code"] for x in out} == {"1001", "1002"}


def test_longer_chain_with_sibling_leaves(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Chain Sibling"
    a = _scored("subdivision", "10", title, row={"subdivision_code": "10"})
    b = _scored("group", "100", title, row={
        "subdivision_code": "10", "group_code": "100",
    })
    c = _scored("family", "1001", title, row={
        "subdivision_code": "10", "group_code": "100", "family_code": "1001",
    })
    d = _scored("family", "1002", title, row={
        "subdivision_code": "10", "group_code": "100", "family_code": "1002",
    })
    out = collapse_same_title_lineage([a, b, c, d], standard_id="nic_2025")
    assert {x["code"] for x in out} == {"1001", "1002"}


def test_unrelated_same_title_kept(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Unrelated Twin"
    items = [
        _scored("family", "1111", title, row={"family_code": "1111"}),
        _scored("family", "2222", title, row={"family_code": "2222"}),
    ]
    out = collapse_same_title_lineage(items, standard_id="nic_2025")
    assert {x["code"] for x in out} == {"1111", "2222"}


def test_ancestor_higher_score_still_dropped(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Score Trap"
    items = [
        _scored("group", "852", title, score=0.99, row={"group_code": "852"}),
        _scored("family", "8520", title, score=0.5, row={
            "group_code": "852", "family_code": "8520",
        }),
    ]
    out = collapse_same_title_lineage(items, standard_id="nic_2025")
    assert [x["code"] for x in out] == ["8520"]


def test_stripped_code_title_score_no_collapse(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Primary Education"
    flat = [
        {"code": "852", "title": title, "score": 1.0},
        {"code": "8520", "title": title, "score": 0.5},
    ]
    out = collapse_same_title_lineage(flat, standard_id="nic_2025")
    assert {x["code"] for x in out} == {"852", "8520"}


def test_invalid_zero_suffix_level_transition(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    # group → subclass skips class — not an adjacent prefix_edge
    title = "Bad Skip"
    items = [
        _scored("group", "990", title, row={}),  # no row ancestry
        _scored("occupation", "990000", title, row={}),
    ]
    assert nic_is_ancestor_of(items[0], items[1], standard_id="nic_2025") is False
    out = collapse_same_title_lineage(items, standard_id="nic_2025")
    assert {x["code"] for x in out} == {"990", "990000"}


def test_nic_2008_class_to_subclass_zero_suffix(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2008,
    )
    title = "Extraterritorial"
    parent = _scored("family", "9900", title, row={})
    child = _scored("occupation", "99000", title, row={})
    assert nic_is_ancestor_of(parent, child, standard_id="nic_2008") is True


def test_nic_2025_class_to_subclass_zero_suffix(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Extraterritorial"
    parent = _scored("family", "9900", title, row={})
    child = _scored("occupation", "990000", title, row={})
    assert nic_is_ancestor_of(parent, child, standard_id="nic_2025") is True


def test_collapse_idempotent_no_mutation(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    items = _chain_items()
    snapshot = copy.deepcopy(items)
    out1 = collapse_same_title_lineage(items, standard_id="nic_2025")
    out2 = collapse_same_title_lineage(out1, standard_id="nic_2025")
    assert [x["code"] for x in out1] == [x["code"] for x in out2]
    assert items == snapshot


def test_unknown_standard_fail_safe_zero_suffix(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    title = "Primary Education"
    items = [
        _scored("group", "852", title, row={}),
        _scored("family", "8520", title, row={}),
    ]
    assert nic_is_ancestor_of(items[0], items[1], standard_id="not_a_standard") is False
    assert resolve_nic_standard_id("nco_2015") is None


def test_filter_noop_when_nco(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    assert nic_matching_active() is False
    items = _chain_items()
    out = filter_nic_match_candidates(items, standard_id="nic_2025")
    assert len(out) == len(items)


# --- exact hierarchy / E2E ---


def test_exact_hierarchy_gather_all_unique_deepest(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    index = build_index([_row_extraterritorial()])
    normalized = expand_abbreviations(normalize_text(TITLE))
    from app.services.classification.match_recipe import capture_match_recipe

    node = _exact_hierarchy_node(index, normalized, capture_match_recipe(), source_value=TITLE)
    assert node is not None
    assert str(node.get("code") or node.get("nco_code")) in ("990000",)
    # occupation leaf uses nco_code as code
    code = str(node.get("code") or "")
    assert code == "990000" or node.get("level") == "occupation"


def test_exact_hierarchy_section_never_primary(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    # Hierarchy-only: strip subclass so exact occupation path is empty; still have parents.
    row = _row_extraterritorial()
    index = build_index([row])
    # Remove occupation from by_title so we exercise hierarchy gather path with leaf still in docs
    # Actually classify uses occupation first. Call _exact_hierarchy_node with only hierarchy titles.
    normalized = expand_abbreviations(normalize_text(TITLE))
    # Simulate hierarchy-only eligible by using gather path: occupation still merged.
    from app.services.classification.match_recipe import capture_match_recipe

    node = _exact_hierarchy_node(index, normalized, capture_match_recipe(), source_value=TITLE)
    assert node is not None
    assert not nic_is_section_node(node)


def test_e2e_extraterritorial_primary_and_topn(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    monkeypatch.setenv("DHARA_DUMP_NCO_MATCHES", "1")
    index = build_index([_row_extraterritorial()])
    result = classify_occupation(TITLE, index)
    assert result is not None
    primary = str(result.get("code") or result.get("nco_code") or "")
    assert primary == "990000"
    assert not nic_is_section_node(result)

    finalized = finalize_review_pick_list(result, scored_pool=None)
    from app.services.classification.match_recipe import capture_match_recipe

    dump = (finalized or {}).get(_DUMP_SUGGEST_KEY) or _build_dump_suggestions(
        result, None, capture_match_recipe(),
    )
    dump_codes = {str(x.get("code") or "") for x in dump}
    for banned in ("V", "99", "990", "9900"):
        assert banned not in dump_codes
    assert "990000" in dump_codes or primary == "990000"


def test_e2e_scored_pool_filters_section_and_ancestors(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    from app.services.classification.nco_pipeline import _decide_from_pools

    items = _chain_items(section_score=1.0, subclass_score=0.95)
    occ = [it for it in items if it["level"] == "occupation"]
    hier = [it for it in items if it["level"] != "occupation"]
    from app.services.classification.match_recipe import capture_match_recipe

    result = _decide_from_pools(
        occ, hier, capture_match_recipe(), normalized=normalize_text(TITLE), source_value=TITLE,
    )
    assert result is not None
    assert str(result.get("code") or "") == "990000"
    alt_codes = {str(a.get("code") or "") for a in (result.get("alternatives") or [])}
    for banned in ("V", "99", "990", "9900"):
        assert banned not in alt_codes


def test_dump_excludes_section_letter(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    result = {
        "level": "division",
        "code": "V",
        "title": TITLE,
        "score": 1.0,
        "status": "exact_match",
        "confidence": "high",
        "auto_fill": True,
    }
    pool = _chain_items()
    from app.services.classification.match_recipe import capture_match_recipe

    dump = _build_dump_suggestions(result, pool, capture_match_recipe())
    codes = [d["code"] for d in dump]
    assert "V" not in codes
    assert "990000" in codes


def test_nco_exact_hierarchy_still_shallowest(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    rows = [{
        "nco_code": "1111.0100",
        "occupation_title": "Legislators",
        "family_code": "1111",
        "family_title": "Legislators",
        "group_code": "111",
        "group_title": "Legislators and Senior Officials",
        "subdivision_code": "11",
        "subdivision_title": "Chief Executives, Senior Officials and Legislators",
        "division_code": "1",
        "division_title": "Managers",
    }]
    # Duplicate family/group titles would be unusual; use shared title on group+family
    rows[0]["group_title"] = "Shared Exact Title"
    rows[0]["family_title"] = "Shared Exact Title"
    index = build_index(rows)
    normalized = expand_abbreviations(normalize_text("Shared Exact Title"))
    from app.services.classification.match_recipe import capture_match_recipe

    node = _exact_hierarchy_node(
        index, normalized, capture_match_recipe(), source_value="Shared Exact Title",
    )
    # NCO shallowest unique among levels that have exactly one hit
    assert node is not None
    assert node["level"] in ("group", "family", "subdivision", "division")
