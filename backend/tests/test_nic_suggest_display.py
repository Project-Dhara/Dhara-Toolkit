"""NIC Suggest chip floors (level_suggest) — NIC only; NCO unchanged.

Fixtures use synthetic codes/titles only (no real industry query strings).
"""

from __future__ import annotations

from app.services.classification.nco_matching import _canonical_level_for_standard
from app.services.classification.nco_pipeline import finalize_review_pick_list
from app.services.classification.nic_scoring import nic_is_hierarchy_ancestor
from app.services.classification.standard_config import NCO_2015, NIC_2008, NIC_2025
from app.services.classification.suggest_display import (
    filter_scored_for_suggest,
    suggest_max_candidates,
    suggest_min_score,
)


def _scored(level, code, title, score, *, row=None):
    return {
        "level": level,
        "code": code,
        "title": title,
        "score": score,
        "doc": {
            "level": level,
            "code": code,
            "title": title,
            "row": row or {},
        },
    }


def test_canonical_mapping_for_chip_floors():
    cfg = NIC_2025
    assert _canonical_level_for_standard(cfg, "subdivision", code="99") == "division"
    assert _canonical_level_for_standard(cfg, "family", code="9900") == "class"
    assert _canonical_level_for_standard(cfg, "occupation", code="990000") == "subclass"
    assert _canonical_level_for_standard(cfg, "group", code="990") == "group"
    assert _canonical_level_for_standard(cfg, "division", code="V") == "section"
    assert _canonical_level_for_standard(cfg, "division", code="99") == "division"


def test_level_suggest_tables_on_nic_only():
    assert NIC_2025.level_suggest == {
        "division": 0.55,
        "group": 0.70,
        "class": 0.5,
        "subclass": 0.440,
    }
    assert NIC_2008.level_suggest == NIC_2025.level_suggest
    assert not (NCO_2015.level_suggest or {})


def test_suggest_min_score_reads_config():
    assert suggest_min_score("subclass", config=NIC_2025) == 0.440
    assert suggest_min_score("class", config=NIC_2025) == 0.5
    assert suggest_min_score("group", config=NIC_2025) == 0.70
    assert suggest_min_score("section", config=NIC_2025) is None
    assert suggest_min_score("subclass", config=NCO_2015) is None


def test_suggest_max_candidates_default_is_five(monkeypatch):
    monkeypatch.delenv("DHARA_SUGGEST_MAX_CANDIDATES", raising=False)
    assert suggest_max_candidates() == 5


def test_nic_is_hierarchy_ancestor_prefix_and_row():
    parent = _scored("family", "0112", "Class parent", 0.7)
    child = _scored(
        "occupation",
        "011201",
        "Different title child",
        0.6,
        row={"family_code": "0112", "group_code": "011"},
    )
    sibling = _scored("occupation", "011301", "Other class leaf", 0.6)
    assert nic_is_hierarchy_ancestor(parent, child) is True
    assert nic_is_hierarchy_ancestor(child, parent) is False
    assert nic_is_hierarchy_ancestor(parent, sibling) is False


def test_filter_subclass_and_group_floors(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    # Codes intentionally non-nested so lineage does not fire; exercises floors + fallback.
    primary = _scored("occupation", "012701", "Primary leaf", 0.40)
    pool = [
        primary,
        _scored("occupation", "912702", "Unrelated leaf above floor", 0.45),  # in (>=0.440)
        _scored("occupation", "912703", "Unrelated leaf below floor", 0.43),  # out (<0.440)
        _scored("group", "431", "Group above floor", 0.70),  # in
        _scored("group", "432", "Group below floor", 0.69),  # out
        _scored("division", "V", "Section node", 1.0),  # section excluded
        _scored("subdivision", "85", "Division above floor", 0.56),  # division floor 0.55 in
        _scored("family", "7740", "Class above floor", 0.51),  # class in (>=0.5); not under 85
        _scored("family", "7750", "Class below floor", 0.49),  # class out (<0.5)
    ]
    picks = filter_scored_for_suggest(pool, primary=primary)
    codes = [p["code"] for p in picks]
    assert codes[0] == "012701"  # primary even below subclass floor
    assert "912703" not in codes
    assert "432" not in codes
    assert "V" not in codes
    assert "7750" not in codes
    # No lineage cluster → fallback score order; cap 5.
    assert len(picks) <= 5
    assert "912702" in codes
    assert "431" in codes
    assert "85" in codes
    assert "7740" in codes


def test_filter_default_cap_is_five(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    monkeypatch.delenv("DHARA_SUGGEST_MAX_CANDIDATES", raising=False)
    primary = _scored("occupation", "100000", "Primary", 0.90)
    pool = [primary]
    for i in range(12):
        # Unrelated codes (not prefix children of 100000) → fallback runners.
        pool.append(
            _scored("occupation", f"2001{i:02d}", f"Alt {i}", 0.60 + i * 0.01)
        )
    picks = filter_scored_for_suggest(pool, primary=primary)
    assert picks[0]["code"] == "100000"
    assert len(picks) == 5


def test_filter_lineage_before_score_fillers(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    primary = _scored(
        "occupation",
        "011201",
        "Leaf A",
        0.55,
        row={"family_code": "0112", "group_code": "011"},
    )
    parent = _scored("family", "0112", "Class parent", 0.52)
    sibling = _scored(
        "occupation",
        "011202",
        "Leaf B",
        0.50,
        row={"family_code": "0112", "group_code": "011"},
    )
    unrelated = _scored("occupation", "465301", "Unrelated high score", 0.95)
    picks = filter_scored_for_suggest(
        [primary, parent, sibling, unrelated],
        primary=primary,
    )
    codes = [p["code"] for p in picks]
    assert codes[0] == "011201"
    # Lineage before score filler, even when filler score is higher.
    assert codes[1:3] == ["0112", "011202"]
    assert "465301" in codes
    assert codes.index("0112") < codes.index("465301")
    assert len(picks) <= 5


def test_filter_primary_is_parent_shows_descendants(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    primary = _scored("family", "0112", "Class parent", 0.80)
    child_a = _scored("occupation", "011201", "Child A", 0.60)
    child_b = _scored("occupation", "011202", "Child B", 0.55)
    unrelated = _scored("occupation", "465301", "Unrelated", 0.99)
    picks = filter_scored_for_suggest(
        [primary, child_a, child_b, unrelated],
        primary=primary,
    )
    codes = [p["code"] for p in picks]
    assert codes[0] == "0112"
    assert codes[1:3] == ["011201", "011202"]
    # Leftover slot may fill with score+floor runner.
    assert "465301" in codes
    assert codes.index("011201") < codes.index("465301")


def test_filter_lineage_over_cap_keeps_highest_scores(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    monkeypatch.delenv("DHARA_SUGGEST_MAX_CANDIDATES", raising=False)
    primary = _scored("family", "0112", "Class parent", 0.90)
    pool = [primary]
    # Six subclass children above subclass floor — only 4 fit after primary.
    scores = [0.80, 0.75, 0.70, 0.65, 0.60, 0.50]
    for i, sc in enumerate(scores):
        pool.append(_scored("occupation", f"01120{i}", f"Child {i}", sc))
    picks = filter_scored_for_suggest(pool, primary=primary)
    assert len(picks) == 5
    assert picks[0]["code"] == "0112"
    rest = [p["code"] for p in picks[1:]]
    assert rest == ["011200", "011201", "011202", "011203"]
    assert "011204" not in rest
    assert "011205" not in rest


def test_filter_lineage_below_floor_falls_back(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    primary = _scored("occupation", "011201", "Leaf", 0.55)
    # Parent below class floor 0.5 → lineage empty after floors → fallback.
    parent = _scored("family", "0112", "Class parent", 0.49)
    unrelated = _scored("occupation", "465301", "Unrelated", 0.80)
    picks = filter_scored_for_suggest(
        [primary, parent, unrelated],
        primary=primary,
    )
    codes = [p["code"] for p in picks]
    assert codes[0] == "011201"
    assert "0112" not in codes
    assert "465301" in codes


def test_filter_unrelated_primary_uses_lineage_in_remaining_top10(monkeypatch):
    """Primary outside the cluster; remaining top-10 still promote parent+kids."""
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    # Mirrors Cultivation/paddy-style dumps: wrong primary, rice lineage in pool.
    primary = _scored("occupation", "015001", "Integrated farming", 0.517)
    wholesale = _scored("occupation", "465302", "Wholesale machinery", 0.541)
    parent = _scored("family", "0112", "Growing of rice", 0.525)
    child_a = _scored("occupation", "011201", "Growing of basmati", 0.473)
    child_b = _scored("occupation", "011202", "Growing of rice", 0.443)
    rain = _scored("occupation", "360002", "Rainwater harvesting", 0.478)
    picks = filter_scored_for_suggest(
        [primary, wholesale, parent, child_a, child_b, rain],
        primary=primary,
    )
    codes = [p["code"] for p in picks]
    assert codes[0] == "015001"
    # Lineage first, then one score filler to reach cap 5.
    assert codes[1:4] == ["0112", "011201", "011202"]
    assert codes[4] == "465302"
    assert "360002" not in codes  # no room under cap 5
    assert len(picks) == 5


def test_filter_noop_when_nco(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    pool = [_scored("occupation", "2512.0100", "Role", 0.9)]
    assert filter_scored_for_suggest(pool, primary=pool[0]) == []


def test_finalize_nic_uses_thresholds(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    review = {
        "level": "occupation",
        "code": "012701",
        "title": "Primary leaf",
        "score": 0.80,
        "status": "needs_review",
        "confidence": "medium",
        "auto_fill": False,
        "needs_manual_review": True,
        "alternatives": [
            # Stale low-score alt must not bypass floors when scored_pool is used.
            {"level": "occupation", "code": "999999", "title": "Stale alt", "score": 0.30},
        ],
    }
    scored_pool = [
        _scored("occupation", "012701", "Primary leaf", 0.80),
        _scored("occupation", "012702", "Sibling above floor", 0.60),
        _scored("occupation", "012703", "Sibling below floor", 0.43),  # below 0.440
        _scored("division", "V", "Section node", 0.99),
    ]
    out = finalize_review_pick_list(review, scored_pool=scored_pool)
    codes = [c["code"] for c in out["candidates"]]
    assert codes[0] == "012701"
    assert "012702" in codes
    assert "012703" not in codes
    assert "999999" not in codes
    assert "V" not in codes
    assert out["ambiguous"] is True


def test_finalize_nco_still_count_capped(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    review = {
        "level": "occupation",
        "code": "2512.0100",
        "title": "Primary role",
        "status": "needs_review",
        "confidence": "low",
        "auto_fill": False,
        "needs_manual_review": True,
        "alternatives": [],
    }
    scored_pool = [
        {
            "level": "occupation",
            "code": f"2512.0{i:03d}",
            "title": f"Role {i}",
            "score": 0.90 - i * 0.01,
            "doc": {"row": {}},
        }
        for i in range(8)
    ]
    scored_pool[0]["code"] = "2512.0100"
    scored_pool[0]["title"] = "Primary role"
    out = finalize_review_pick_list(review, scored_pool=scored_pool)
    # primary + up to 5 runners from _mixed_alternatives(limit=5) path
    assert out["ambiguous"] is True
    assert len(out["candidates"]) <= 6
    assert out["candidates"][0]["code"] == "2512.0100"
