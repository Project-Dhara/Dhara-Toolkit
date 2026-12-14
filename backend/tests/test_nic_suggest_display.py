"""NIC Suggest chip floors (level_suggest) — NIC only; NCO unchanged.

Fixtures use synthetic codes/titles only (no real industry query strings).
"""

from __future__ import annotations

from app.services.classification.nco_matching import _canonical_level_for_standard
from app.services.classification.nco_pipeline import finalize_review_pick_list
from app.services.classification.standard_config import NCO_2015, NIC_2008, NIC_2025
from app.services.classification.suggest_display import (
    filter_scored_for_suggest,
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


def test_filter_subclass_and_group_floors(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    primary = _scored("occupation", "012701", "Primary leaf", 0.40)
    pool = [
        primary,
        _scored("occupation", "012702", "Sibling above floor", 0.45),  # in (>=0.440)
        _scored("occupation", "012703", "Sibling below floor", 0.43),  # out (<0.440)
        _scored("group", "431", "Group above floor", 0.70),  # in
        _scored("group", "432", "Group below floor", 0.69),  # out
        _scored("division", "V", "Section node", 1.0),  # section excluded
        _scored("subdivision", "85", "Division above floor", 0.56),  # division floor 0.55 in
        _scored("family", "8540", "Class above floor", 0.51),  # class in (>=0.5)
        _scored("family", "8550", "Class below floor", 0.49),  # class out (<0.5)
    ]
    picks = filter_scored_for_suggest(pool, primary=primary)
    codes = [p["code"] for p in picks]
    assert codes[0] == "012701"  # primary even below subclass floor
    assert "012702" in codes
    assert "012703" not in codes
    assert "431" in codes
    assert "432" not in codes
    assert "V" not in codes
    assert "85" in codes
    assert "8540" in codes
    assert "8550" not in codes


def test_filter_full_pool_not_pretruncated_to_five(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    monkeypatch.setenv("DHARA_SUGGEST_MAX_CANDIDATES", "15")
    primary = _scored("occupation", "100000", "Primary", 0.90)
    pool = [primary]
    for i in range(12):
        pool.append(
            _scored("occupation", f"1001{i:02d}", f"Alt {i}", 0.60 + i * 0.01)
        )
    picks = filter_scored_for_suggest(pool, primary=primary)
    # primary + 12 above-floor subclass runners (all >= 0.440) under cap 15
    assert len(picks) == 13
    assert picks[0]["code"] == "100000"
    assert len(picks) > 6  # proves we did not pre-truncate to top-5 runners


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
