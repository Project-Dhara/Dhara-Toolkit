"""Retrieval limits follow the captured standard."""
from app.services.classification import nco_matching as matching
from app.services.classification import nco_pipeline as pipe
from app.services.classification.match_recipe import capture_match_recipe
from app.services.classification.nco_pipeline import build_index, expand_abbreviations, normalize_text
from app.services.classification.standard_config import NIC_2008, NIC_2025


def _rows(prefix: str, n: int = 40):
    rows = []
    for i in range(n):
        rows.append({
            "nco_code": f"{prefix}{i:02d}",
            "occupation_title": f"Shared clerk role {i} alpha",
            "family_code": "4111",
            "family_title": "General Office Clerks",
            "group_code": "411",
            "group_title": "General Office Clerks",
            "subdivision_code": "41",
            "subdivision_title": "General and Keyboard Clerks",
            "division_code": "4",
            "division_title": "Clerical Support Workers",
        })
    return rows


def _retrieve_limits(monkeypatch):
    seen = {"fuzzy": [], "semantic": []}
    original_fuzzy = pipe._fuzzy_top
    original_semantic = pipe._semantic_hits

    def fuzzy(index, normalized, k):
        seen["fuzzy"].append(k)
        return original_fuzzy(index, normalized, k)

    def semantic(index, query_text, query_tokens, k):
        seen["semantic"].append(k)
        return original_semantic(index, query_text, query_tokens, k)

    monkeypatch.setattr(pipe, "_fuzzy_top", fuzzy)
    monkeypatch.setattr(pipe, "_semantic_hits", semantic)
    return seen


def test_nco_retrieval_uses_k_10_and_shortlist_25(monkeypatch):
    previous = matching.get_active_config().id
    matching.set_active_config_key("nco_2015")
    seen = _retrieve_limits(monkeypatch)
    try:
        index = build_index(_rows("41"))
        recipe = capture_match_recipe()
        normalized = expand_abbreviations(normalize_text("shared clerk role"))
        ordered, *_rest = pipe._retrieve(index, normalized, pipe._tokens(normalized), recipe)
        assert recipe.semantic_k == 10
        assert recipe.shortlist == 25
        assert seen["fuzzy"] == [10]
        assert seen["semantic"] == [10]
        assert len(ordered) <= 25
        assert pipe._REVIEW_HIERARCHY_K == 20
    finally:
        matching.set_active_config_key(previous)


def test_nic_retrieval_keeps_k_25_and_shortlist_50(monkeypatch):
    previous = matching.get_active_config().id
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    seen = _retrieve_limits(monkeypatch)
    try:
        index = build_index(_rows("82"))
        recipe = capture_match_recipe()
        normalized = expand_abbreviations(normalize_text("shared clerk role"))
        ordered, *_rest = pipe._retrieve(index, normalized, pipe._tokens(normalized), recipe)
        assert recipe.config_key == "nic_2025"
        assert recipe.semantic_k == 25
        assert recipe.shortlist == 50
        assert seen["fuzzy"] == [25]
        assert seen["semantic"] == [25]
        assert len(ordered) <= 50
        assert len(ordered) > 25
        assert pipe._REVIEW_HIERARCHY_K == 20
        assert NIC_2008.id == "nic_2008"
    finally:
        matching.set_active_config_key(previous)


def test_limits_follow_active_standard_across_switches():
    previous = matching.get_active_config().id
    try:
        matching.set_active_config_key("nco_2015")
        nco = capture_match_recipe()
        matching.set_active_config_key("nic_2025")
        nic = capture_match_recipe()
        matching.set_active_config_key("nco_2015")
        nco_again = capture_match_recipe()
        assert (nco.semantic_k, nco.shortlist) == (10, 25)
        assert (nic.semantic_k, nic.shortlist) == (25, 50)
        assert (nco_again.semantic_k, nco_again.shortlist) == (10, 25)
    finally:
        matching.set_active_config_key(previous)
