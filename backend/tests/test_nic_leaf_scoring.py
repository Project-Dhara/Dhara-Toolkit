"""NIC Sub-class scoring uses Class-level _combine weights; identity preserved."""

from __future__ import annotations

from types import SimpleNamespace

from app.services.classification.nco_pipeline import (
    _LEVEL_WEIGHTS,
    _combine,
    _score_pool,
    _tokens,
    build_index,
    expand_abbreviations,
    normalize_text,
)
from app.services.classification.nic_scoring import (
    nic_leaf_combine_weights,
    nic_matching_active,
)
from app.services.classification.standard_config import NCO_2015, NIC_2008, NIC_2025


def _nic_row(
    *,
    leaf="822000",
    leaf_title="Activities of call centres",
    family="8220",
    family_title="Activities of call centres",
    group="822",
    group_title="Activities of call centres",
    subdivision="82",
    subdivision_title="Office administrative and support activities",
    division="N",
    division_title="Administrative and support service activities",
):
    return {
        "nco_code": leaf,
        "occupation_title": leaf_title,
        "family_code": family,
        "family_title": family_title,
        "group_code": group,
        "group_title": group_title,
        "subdivision_code": subdivision,
        "subdivision_title": subdivision_title,
        "division_code": division,
        "division_title": division_title,
    }


def _qset(text: str) -> set[str]:
    return set(_tokens(expand_abbreviations(normalize_text(text))))


def _score_leaf(index, query: str):
    normalized = expand_abbreviations(normalize_text(query))
    qset = set(_tokens(normalized))
    shortlist = [(0, [{"method": "exact", "rank": 1, "score": 1.0}])]
    from app.services.classification.match_recipe import capture_match_recipe

    return _score_pool(
        index, normalized, qset, shortlist, {}, 0.0, {}, set(), False, capture_match_recipe(),
    )


def test_nic_class_weights_match_nic_slot_table():
    """NIC class weights stay on the NIC table, not the restored NCO family table."""
    from app.services.classification.nco_pipeline import _NIC_SLOT_WEIGHTS

    family = _NIC_SLOT_WEIGHTS["family"]
    for cfg in (NIC_2008, NIC_2025):
        klass = cfg.weights["class"]
        for key in ("semantic", "rerank", "lexical", "context", "hierarchy"):
            assert klass[key] == family[key]
    assert _LEVEL_WEIGHTS["family"]["semantic"] == 0.15
    assert _LEVEL_WEIGHTS["family"]["lexical"] == 0.35


def test_nic_leaf_combine_weights_matches_active_class_config(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    got = nic_leaf_combine_weights()
    assert got == dict(NIC_2025.weights["class"])
    assert got != _LEVEL_WEIGHTS["occupation"]


def test_nic_leaf_combine_weights_none_when_nco(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    assert nic_matching_active() is False
    assert nic_leaf_combine_weights() is None


def test_nic_leaf_combine_weights_none_when_class_missing(monkeypatch, caplog):
    broken = SimpleNamespace(id="nic_2025", weights={})
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: broken,
    )
    assert nic_matching_active() is True
    with caplog.at_level("ERROR"):
        assert nic_leaf_combine_weights() is None
    assert "weights['class']" in caplog.text or "class" in caplog.text.lower()


def test_combine_override_renormalizes_without_alias(monkeypatch):
    from app.services.classification.match_recipe import capture_match_recipe

    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    recipe = capture_match_recipe()
    signals = {
        "semantic": 0.4, "rerank": 0.5, "lexical": 0.6,
        "alias": 0.0, "context": 0.0, "hierarchy": 0.2,
    }
    occ = _combine(signals, False, True, level="occupation", recipe=recipe)
    klass = _combine(
        signals, False, True, level="family", weights=dict(NIC_2025.weights["class"]),
    )
    assert occ != klass
    fam = _combine(signals, False, True, level="family", recipe=recipe)
    assert abs(klass - fam) < 1e-12


def test_nic_subclass_no_query_in_title_bonus(monkeypatch):
    """qset <= title_tokens (extra title words): NIC skips first +0.04; NCO applies it."""
    query = "call centre"
    title = "call centre activities extra"
    qset = _qset(query)
    title_tokens = set(_tokens(expand_abbreviations(normalize_text(title))))
    assert qset <= title_tokens
    assert not title_tokens <= qset

    row = _nic_row(leaf_title=title)
    index = build_index([row])

    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    nic_item = _score_leaf(index, query)[0]
    nic_base = _combine(
        nic_item["signals"],
        use_context=False,
        use_hierarchy=True,
        level="family",
        weights=dict(NIC_2025.weights["class"]),
    )
    assert abs(nic_item["score"] - nic_base) < 1e-9

    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    nco_item = _score_leaf(index, query)[0]
    nco_base = _combine(
        nco_item["signals"], use_context=False, use_hierarchy=True, level="occupation",
    )
    assert abs(nco_item["score"] - min(1.0, nco_base + 0.04)) < 1e-9


def test_nic_subclass_title_in_query_bonus_retained(monkeypatch):
    """title_tokens <= qset: NIC still applies second-branch +0.04."""
    query = "activities of call centres extra extra"
    title = "call centres"
    qset = _qset(query)
    title_tokens = set(_tokens(expand_abbreviations(normalize_text(title))))
    assert title_tokens <= qset
    assert not qset <= title_tokens

    row = _nic_row(leaf_title=title)
    index = build_index([row])
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    item = _score_leaf(index, query)[0]
    base = _combine(
        item["signals"],
        use_context=False,
        use_hierarchy=True,
        level="family",
        weights=dict(NIC_2025.weights["class"]),
    )
    assert abs(item["score"] - min(1.0, base + 0.04)) < 1e-9


def test_nic_vs_nco_isolation_weights(monkeypatch):
    row = _nic_row(leaf_title="Software Developer unique leaf")
    index = build_index([row])
    query = "packaging activities something"

    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    nic = _score_leaf(index, query)[0]
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )
    nco = _score_leaf(index, query)[0]
    assert nic["signals"]["lexical"] == nco["signals"]["lexical"]
    nic_from_class = _combine(
        nic["signals"], False, True, level="family", weights=dict(NIC_2025.weights["class"]),
    )
    nco_from_occ = _combine(nco["signals"], False, True, level="occupation")
    assert abs(nic["score"] - nic_from_class) < 1e-9 or abs(
        nic["score"] - min(1.0, nic_from_class + 0.04)
    ) < 1e-9
    assert abs(nco["score"] - nco_from_occ) < 1e-9 or abs(
        nco["score"] - min(1.0, nco_from_occ + 0.04)
    ) < 1e-9
    assert nic["score"] != nco["score"] or nic["signals"] == nco["signals"]


def test_subclass_lexical_identity_uses_leaf_title(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    row = _nic_row(
        leaf_title="Growing of paddy rice",
        family_title="Activities of call centres",
    )
    index = build_index([row])
    query = "growing of paddy rice"
    item = _score_leaf(index, query)[0]
    assert item["title"] == "Growing of paddy rice"
    assert "paddy" in index["docs"][0]["title_tokens"]
    assert "paddy" not in set(_tokens(normalize_text(row["family_title"])))
    assert item["lexical"] > 0.5


def test_semantic_identity_from_leaf_index(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    row = _nic_row(leaf_title="Unique leaf embedding title xyz")
    index = build_index([row])
    semantic_scores = {0: 0.77}
    normalized = expand_abbreviations(normalize_text("unique leaf embedding title xyz"))
    qset = set(_tokens(normalized))
    from app.services.classification.match_recipe import capture_match_recipe

    scored = _score_pool(
        index, normalized, qset, [(0, [{"method": "tfidf", "rank": 1, "score": 0.5}])],
        {}, 0.0, semantic_scores, set(), False, capture_match_recipe(),
    )
    assert scored[0]["semantic"] == 0.77
    assert scored[0]["signals"]["semantic"] == 0.77


def test_unrelated_subclass_does_not_mirror_parent_class(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    related = _nic_row(
        leaf="822000",
        leaf_title="Activities of call centres",
        family="8220",
        family_title="Activities of call centres",
    )
    other = _nic_row(
        leaf="01111",
        leaf_title="Growing of wheat",
        family="0111",
        family_title="Growing of cereals",
        group="011",
        group_title="Growing of non-perennial crops",
        subdivision="01",
        subdivision_title="Crop and animal production",
        division="A",
        division_title="Agriculture",
    )
    index = build_index([related, other])
    query = "activities of call centres"
    normalized = expand_abbreviations(normalize_text(query))
    qset = set(_tokens(normalized))
    shortlist = [
        (0, [{"method": "exact", "rank": 1, "score": 1.0}]),
        (1, [{"method": "fuzzy", "rank": 2, "score": 0.2}]),
    ]
    from app.services.classification.match_recipe import capture_match_recipe

    scored = _score_pool(
        index, normalized, qset, shortlist, {}, 0.0, {}, set(), False, capture_match_recipe(),
    )
    by_code = {item["code"]: item for item in scored}
    assert by_code["822000"]["score"] > by_code["01111"]["score"]
    assert by_code["01111"]["title"] == "Growing of wheat"


def test_hierarchy_class_regression_unchanged_vs_family_combine(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    row = _nic_row()
    index = build_index([row])
    hierarchy = index["hierarchy"]
    family_idxs = [
        i for i, d in enumerate(hierarchy["docs"]) if d["level"] == "family"
    ]
    assert family_idxs
    idx = family_idxs[0]
    query = "activities of call centres"
    normalized = expand_abbreviations(normalize_text(query))
    qset = set(_tokens(normalized))
    from app.services.classification.match_recipe import capture_match_recipe

    scored = _score_pool(
        hierarchy,
        normalized,
        qset,
        [(idx, [{"method": "exact", "rank": 1, "score": 1.0}])],
        {},
        0.0,
        {},
        set(),
        False,
        capture_match_recipe(),
    )
    item = scored[0]
    expected = _combine(item["signals"], False, True, level="family", recipe=capture_match_recipe())
    title_tokens = hierarchy["docs"][idx]["title_tokens"]
    if qset and title_tokens and title_tokens <= qset:
        expected = min(1.0, expected + 0.04)
    if item["fuzzy"] >= 0.96:
        expected = max(expected, 0.93)
    assert abs(item["score"] - expected) < 1e-9
    assert item["level"] == "family"


def test_call_centre_diagnostic_records_signals_no_required_delta(monkeypatch):
    """Capture before/after combine scores; no assertion that leaf score rises."""
    row = _nic_row()
    index = build_index([row])
    query = "Call centre and customer supp"
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    after = _score_leaf(index, query)[0]
    signals = after["signals"]
    before_combine = _combine(signals, False, True, level="occupation")
    after_combine = _combine(
        signals, False, True, level="family", weights=dict(NIC_2025.weights["class"]),
    )
    snapshot = {
        "signals": dict(signals),
        "before_occupation_combine": before_combine,
        "after_class_combine": after_combine,
        "after_score_pool": after["score"],
        "leaf_title": after["title"],
        "leaf_code": after["code"],
    }
    assert snapshot["signals"].keys() >= {
        "semantic", "rerank", "lexical", "alias", "context", "hierarchy",
    }
    assert snapshot["leaf_code"] == "822000"
    # Diagnostic only: both numbers recorded; gap may or may not shrink.
    assert isinstance(snapshot["before_occupation_combine"], float)
    assert isinstance(snapshot["after_class_combine"], float)

    hierarchy = index["hierarchy"]
    family_idx = next(
        i for i, d in enumerate(hierarchy["docs"]) if d.get("code") == "8220"
    )
    normalized = expand_abbreviations(normalize_text(query))
    qset = set(_tokens(normalized))
    from app.services.classification.match_recipe import capture_match_recipe

    class_item = _score_pool(
        hierarchy,
        normalized,
        qset,
        [(family_idx, [{"method": "exact", "rank": 1, "score": 1.0}])],
        {},
        0.0,
        {},
        set(),
        False,
        capture_match_recipe(),
    )[0]
    class_expected = _combine(
        class_item["signals"], False, True, level="family", recipe=capture_match_recipe(),
    )
    fam_tokens = hierarchy["docs"][family_idx]["title_tokens"]
    if qset and fam_tokens and fam_tokens <= qset:
        class_expected = min(1.0, class_expected + 0.04)
    assert abs(class_item["score"] - class_expected) < 1e-9
