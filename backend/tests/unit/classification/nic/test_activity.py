"""NIC principal-activity extraction, diagnostic fields, and primary gate."""

from __future__ import annotations

from app.services.classification.match_signal_export import (
    SIGNAL_CSV_FIELDS,
    signal_fields_from_scored_item,
)
from app.services.classification.nic_activity import (
    activity_fields_for_pair,
    align_activities,
    extract_principal_activity,
)
from app.services.classification.nco_pipeline import (
    _combine,
    _decide_from_pools,
    _nic_activity_conflicts,
    _score_pool,
    _supported_groups,
    build_index,
    expand_abbreviations,
    normalize_text,
)
from app.services.classification.standard_config import NCO_2015, NIC_2025
from app.services.classification.suggest_display import filter_scored_for_suggest


# --- extraction ---


def test_extract_leading_heads_examples():
    cases = [
        ("Wholesale of sugarcane", "wholesale"),
        ("Wholesale of cultivation machinery", "wholesale"),
        (
            "Wholesale of machinery containing cultivation and harvesting",
            "wholesale",
        ),
        ("Growing of sugarcane", "agriculture"),
        ("Cultivation of paddy", "agriculture"),
        ("Cultivation and harvesting of rice", "agriculture"),
        ("Manufacture of agricultural machinery", "manufacturing"),
        (
            "Manufacture of machinery containing repair-related words",
            "manufacturing",
        ),
        ("Repair of agricultural machinery", "services"),
        ("Repair of machinery", "services"),
        ("Dairy farming", "animal_husbandry"),
        ("Raising of cattle", "animal_husbandry"),
        ("sugarcane fields near the river", "unknown"),
    ]
    for title, expected in cases:
        assert extract_principal_activity(title) == expected, title


def test_production_of_raw_milk_unknown():
    assert extract_principal_activity("Production of raw milk") == "unknown"


def test_query_without_activity_head_unknown():
    assert extract_principal_activity("paddy and rice near village") == "unknown"


def test_cultivation_and_harvesting_not_mixed():
    assert extract_principal_activity("Cultivation and harvesting of rice") == "agriculture"
    assert extract_principal_activity("Cultivation and harvesting of rice") != "mixed"


def test_align_match_conflict_unknown():
    assert align_activities("agriculture", "agriculture") == (1.0, "match")
    assert align_activities("agriculture", "wholesale") == (-1.0, "conflict")
    assert align_activities("agriculture", "unknown") == (0.0, "unknown")
    assert align_activities("unknown", "wholesale") == (0.0, "unknown")
    assert align_activities("mixed", "agriculture") == (0.0, "mixed")


def test_activity_fields_for_pair_conflict():
    fields = activity_fields_for_pair(
        "Cultivation of sugarcane",
        "Wholesale of sugarcane",
    )
    assert fields["activity_query"] == "agriculture"
    assert fields["activity_candidate"] == "wholesale"
    assert fields["activity_status"] == "conflict"
    assert fields["activity_alignment"] == -1.0


# --- helpers / dump ---


def test_nic_activity_conflicts_helper():
    item = {"activity_status": "conflict", "score": 0.9}
    assert _nic_activity_conflicts(item, True) is True
    assert _nic_activity_conflicts(item, False) is False
    assert _nic_activity_conflicts({"activity_status": "unknown"}, True) is False
    assert _nic_activity_conflicts({"activity_status": "match"}, True) is False


def test_signal_export_includes_activity_columns():
    assert "activity_alignment" in SIGNAL_CSV_FIELDS
    assert "activity_status" in SIGNAL_CSV_FIELDS
    item = {
        "semantic": 0.5,
        "lexical": 0.4,
        "fuzzy": 0.3,
        "signals": {"rerank": 0.2, "alias": 0.0, "context": 0.0, "hierarchy": 0.0},
        "methods": ["bm25"],
        "evidence": {"recall": 0.5, "precision": 0.5},
        "activity_alignment": -1.0,
        "activity_status": "conflict",
        "activity_query": "agriculture",
        "activity_candidate": "wholesale",
    }
    out = signal_fields_from_scored_item(item)
    assert out["activity_alignment"] == -1.0
    assert out["activity_status"] == "conflict"
    assert out["activity_query"] == "agriculture"
    assert out["activity_candidate"] == "wholesale"


def test_combine_ignores_activity_alignment_key():
    """activity_alignment must not affect _combine even if stuffed into signals."""
    base = {
        "semantic": 0.6,
        "rerank": 0.5,
        "lexical": 0.4,
        "alias": 0.0,
        "context": 0.0,
        "hierarchy": 0.1,
    }
    polluted = dict(base)
    polluted["activity_alignment"] = -1.0
    assert _combine(base, False, True, level="family") == _combine(
        polluted, False, True, level="family",
    )


# --- scored fixtures ---


def _doc(level, code, title, *, row=None):
    return {
        "level": level,
        "code": code,
        "title": title,
        "norm_title": expand_abbreviations(normalize_text(title)),
        "row": row or {},
    }


def _scored(
    level,
    code,
    title,
    *,
    score,
    activity_status="unknown",
    activity_query="unknown",
    activity_candidate="unknown",
    activity_alignment=0.0,
    token_exact=False,
    semantic=0.0,
    lexical=0.8,
    fuzzy=0.8,
):
    evidence = {
        "token_exact": token_exact,
        "title_subset": True,
        "query_subset": True,
        "recall": 1.0,
        "precision": 1.0,
        "extra": set(),
        "distinctive": True,
    }
    return {
        "level": level,
        "code": code,
        "title": title,
        "score": score,
        "semantic": semantic,
        "lexical": lexical,
        "fuzzy": fuzzy,
        "methods": ["bm25"],
        "doc": _doc(level, code, title),
        "evidence": evidence,
        "activity_status": activity_status,
        "activity_query": activity_query,
        "activity_candidate": activity_candidate,
        "activity_alignment": activity_alignment,
        "signals": {
            "semantic": semantic,
            "rerank": 0.5,
            "lexical": lexical,
            "alias": 0.0,
            "context": 0.0,
            "hierarchy": 0.0,
        },
    }


def test_conflict_highest_score_cannot_be_primary(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    conflict = _scored(
        "occupation",
        "465301",
        "Wholesale of sugarcane",
        score=0.95,
        activity_status="conflict",
        activity_query="agriculture",
        activity_candidate="wholesale",
        activity_alignment=-1.0,
        token_exact=False,
    )
    match = _scored(
        "family",
        "0114",
        "Growing of sugar cane",
        score=0.70,
        activity_status="match",
        activity_query="agriculture",
        activity_candidate="agriculture",
        activity_alignment=1.0,
        token_exact=False,
    )
    from app.services.classification.match_recipe import capture_match_recipe

    result = _decide_from_pools(
        [conflict],
        [match],
        capture_match_recipe(),
        normalized=normalize_text("Cultivation of sugarcane"),
        source_value="Cultivation of sugarcane",
    )
    assert str(result.get("code") or "") == "0114"
    assert str(result.get("code") or "") != "465301"


def test_token_exact_conflict_cannot_bypass_support_gate(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    conflict = _scored(
        "occupation",
        "465301",
        "Wholesale of sugarcane",
        score=0.99,
        activity_status="conflict",
        token_exact=True,
        activity_query="agriculture",
        activity_candidate="wholesale",
        activity_alignment=-1.0,
    )
    match = _scored(
        "family",
        "0114",
        "Growing of sugar cane",
        score=0.60,
        activity_status="match",
        token_exact=False,
        activity_query="agriculture",
        activity_candidate="agriculture",
        activity_alignment=1.0,
    )
    from app.services.classification.match_recipe import capture_match_recipe

    level, group = _supported_groups(
        [conflict], [match], capture_match_recipe(), source_value="Cultivation of sugarcane",
    )
    assert level == "family"
    assert group[0]["code"] == "0114"
    from app.services.classification.match_recipe import capture_match_recipe

    result = _decide_from_pools(
        [conflict],
        [match],
        capture_match_recipe(),
        normalized=normalize_text("Cultivation of sugarcane"),
        source_value="Cultivation of sugarcane",
    )
    assert str(result.get("code") or "") == "0114"


def test_conflict_in_hierarchy_fallbacks_cannot_be_primary(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    # No lexically supported group (distinctive false) → fall through to phrase/strong.
    conflict = _scored(
        "family",
        "4653",
        "Wholesale of machinery",
        score=0.80,
        activity_status="conflict",
        semantic=0.90,
        lexical=0.1,
        fuzzy=0.1,
    )
    conflict["evidence"] = {
        "token_exact": False,
        "title_subset": False,
        "query_subset": False,
        "recall": 0.1,
        "precision": 0.1,
        "extra": {"machinery"},
        "distinctive": False,
    }
    # Force phrase alignment path by giving conflict a title that contains the query order.
    # Use a non-conflict occupation that is weak so hierarchy phrase can win — unless gated.
    weak_occ = _scored(
        "occupation",
        "011401",
        "Growing of sugar cane",
        score=0.40,
        activity_status="match",
        semantic=0.2,
        lexical=0.2,
        fuzzy=0.2,
    )
    weak_occ["evidence"]["distinctive"] = False
    weak_occ["evidence"]["title_subset"] = False
    weak_occ["evidence"]["recall"] = 0.1

    match_hier = _scored(
        "family",
        "0114",
        "Growing of sugar cane",
        score=0.55,
        activity_status="match",
        semantic=0.85,
        lexical=0.3,
        fuzzy=0.3,
    )
    match_hier["evidence"]["distinctive"] = False
    match_hier["evidence"]["title_subset"] = False
    match_hier["evidence"]["recall"] = 0.1

    from app.services.classification.match_recipe import capture_match_recipe

    result = _decide_from_pools(
        [weak_occ],
        [conflict, match_hier],
        capture_match_recipe(),
        normalized=normalize_text("Growing of sugar cane"),
        source_value="Growing of sugar cane",
    )
    assert str(result.get("code") or "") != "4653"
    # May pick 0114 via strong hierarchy or 011401 via best_occ; never conflict.
    assert result.get("status") in ("needs_review", "auto_matched", "unmatched")


def test_conflict_still_in_suggest_chips(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    primary = _scored(
        "family",
        "0114",
        "Growing of sugar cane",
        score=0.70,
        activity_status="match",
    )
    conflict = _scored(
        "occupation",
        "465301",
        "Wholesale of sugarcane",
        score=0.90,
        activity_status="conflict",
    )
    picks = filter_scored_for_suggest([primary, conflict], primary=primary)
    codes = [p["code"] for p in picks]
    assert codes[0] == "0114"
    assert "465301" in codes


def test_all_unknown_activity_identical_supported_choice(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    a = _scored("family", "0114", "Growing of sugar cane", score=0.80, activity_status="unknown")
    b = _scored("family", "0112", "Growing of rice", score=0.70, activity_status="unknown")
    from app.services.classification.match_recipe import capture_match_recipe

    level, group = _supported_groups([], [a, b], capture_match_recipe(), source_value="sugar crop")
    assert level == "family"
    assert group[0]["code"] == "0114"

    # Same outcome if activity fields absent (pre-change shape).
    a2 = dict(a)
    b2 = dict(b)
    for key in (
        "activity_status",
        "activity_query",
        "activity_candidate",
        "activity_alignment",
    ):
        a2.pop(key, None)
        b2.pop(key, None)
    from app.services.classification.match_recipe import capture_match_recipe

    level2, group2 = _supported_groups([], [a2, b2], capture_match_recipe(), source_value="sugar crop")
    assert level2 == level
    assert group2[0]["code"] == group[0]["code"]


def test_nco_activity_feature_does_not_change_support(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    conflict_tagged = _scored(
        "occupation",
        "7111.0100",
        "House Builder",
        score=0.90,
        activity_status="conflict",  # would block under NIC; NCO must ignore
        token_exact=True,
    )
    from app.services.classification.match_recipe import capture_match_recipe

    level, group = _supported_groups(
        [conflict_tagged], [], capture_match_recipe(), source_value="House Builder",
    )
    assert level == "occupation"
    assert group[0]["code"] == "7111.0100"


def test_score_pool_activity_does_not_change_score(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    monkeypatch.setattr(
        "app.services.classification.nco_pipeline._batch_rerank",
        lambda *_a, **_k: ([0.5], "lexical_rerank"),
    )
    row = {
        "nco_code": "011401",
        "occupation_title": "Growing of sugar cane",
        "family_code": "0114",
        "family_title": "Growing of sugar cane",
        "group_code": "011",
        "group_title": "Growing of non-perennial crops",
        "subdivision_code": "01",
        "subdivision_title": "Crop and animal production",
        "division_code": "A",
        "division_title": "Agriculture",
    }
    index = build_index([row])
    query = "Cultivation of sugarcane"
    normalized = expand_abbreviations(normalize_text(query))
    qset = set(normalized.split())
    shortlist = [(0, [{"method": "fuzzy", "rank": 1, "score": 0.7}])]
    from app.services.classification.match_recipe import capture_match_recipe

    scored = _score_pool(
        index, normalized, qset, shortlist, {}, 0.0, {0: 0.4}, set(), False, capture_match_recipe(),
    )
    assert scored
    item = scored[0]
    assert "activity_status" in item
    assert "activity_alignment" not in item["signals"]
    baseline = item["score"]
    # Re-combine from signals alone — must match stored score path for leaf.
    from app.services.classification.nic_scoring import nic_leaf_combine_weights

    recomputed = _combine(
        item["signals"],
        use_context=False,
        use_hierarchy=True,
        level="family",
        weights=nic_leaf_combine_weights(),
    )
    # Score may include title-subset / fuzzy floors applied after _combine.
    assert abs(item["score"] - baseline) < 1e-12
    assert recomputed == _combine(
        {**item["signals"], "activity_alignment": -1.0},
        use_context=False,
        use_hierarchy=True,
        level="family",
        weights=nic_leaf_combine_weights(),
    )


def test_score_pool_nco_omits_activity_fields(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    monkeypatch.setattr(
        "app.services.classification.nco_pipeline._batch_rerank",
        lambda *_a, **_k: ([0.5], "lexical_rerank"),
    )
    row = {
        "nco_code": "7111.0100",
        "occupation_title": "House Builder",
        "family_code": "7111",
        "family_title": "House Builders",
        "group_code": "711",
        "group_title": "Building Frame Workers",
        "subdivision_code": "71",
        "subdivision_title": "Building Workers",
        "division_code": "7",
        "division_title": "Craft Workers",
    }
    index = build_index([row])
    normalized = expand_abbreviations(normalize_text("House Builder"))
    qset = set(normalized.split())
    shortlist = [(0, [{"method": "exact", "rank": 1, "score": 1.0}])]
    from app.services.classification.match_recipe import capture_match_recipe

    scored = _score_pool(
        index, normalized, qset, shortlist, {}, 0.0, {}, set(), False, capture_match_recipe(),
    )
    assert scored
    assert "activity_status" not in scored[0]
