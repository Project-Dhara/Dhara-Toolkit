"""NIC combine identity and restored NCO family/group weights."""
from app.services.classification import nco_matching as matching
from app.services.classification.match_recipe import capture_match_recipe
from app.services.classification.nco_pipeline import _combine
from app.services.classification.nic_scoring import nic_leaf_combine_weights
from app.services.classification.standard_config import NIC_2025, NCO_2015

# Today's NIC storage-slot table, recorded before the NCO weight restore.
_NIC_BASELINE_WEIGHTS = {
    "occupation": {
        "semantic": 0.30, "rerank": 0.30, "lexical": 0.15,
        "alias": 0.10, "context": 0.10, "hierarchy": 0.05,
    },
    "family": {
        "semantic": 0.08, "rerank": 0.35, "lexical": 0.42,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "group": {
        "semantic": 0.08, "rerank": 0.35, "lexical": 0.42,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "subdivision": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
    "division": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
}

SIGNALS = {
    "semantic": 0.41,
    "rerank": 0.62,
    "lexical": 0.53,
    "alias": 0.0,
    "context": 0.27,
    "hierarchy": 0.15,
}


def _norm_and_score(table, signals, level, use_context, use_hierarchy):
    names = ["semantic", "rerank", "lexical"]
    if level == "occupation" or signals.get("alias"):
        names.append("alias")
    if use_context and table.get("context"):
        names.append("context")
    if use_hierarchy and table.get("hierarchy"):
        names.append("hierarchy")
    total = sum(table[name] for name in names) or 1.0
    score = sum(table[name] * signals.get(name, 0.0) for name in names) / total
    return total, score


def test_nic_combine_matches_pre_split_scores(monkeypatch):
    previous = matching.get_active_config().id
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    try:
        recipe = capture_match_recipe()
        canonical = {
            "subclass": "occupation",
            "class": "family",
            "group": "group",
            "division": "subdivision",
            "section": "division",
        }
        assert set(canonical.values()) == {"occupation", "family", "group", "subdivision", "division"}
        slots = list(canonical.values())
        for level in slots:
            for alias in (False, True):
                for use_context in (False, True):
                    for use_hierarchy in (False, True):
                        signals = dict(SIGNALS)
                        if alias:
                            signals["alias"] = 1.0
                        score = _combine(
                            signals,
                            use_context,
                            use_hierarchy,
                            level=level,
                            recipe=recipe,
                        )
                        expected_norm, expected_score = _norm_and_score(
                            _NIC_BASELINE_WEIGHTS[level],
                            signals,
                            level,
                            use_context,
                            use_hierarchy,
                        )
                        actual_norm, _actual = _norm_and_score(
                            recipe.level_weights[level],
                            signals,
                            level,
                            use_context,
                            use_hierarchy,
                        )
                        assert abs(score - expected_score) <= 1e-12
                        assert abs(actual_norm - expected_norm) <= 1e-12
        for canonical_name, slot in canonical.items():
            for key in ("semantic", "rerank", "lexical", "context", "hierarchy"):
                assert recipe.level_weights[slot][key] == _NIC_BASELINE_WEIGHTS[slot][key]
            assert canonical_name
        # subclass leaf override stays the NIC class table.
        leaf = _combine(
            SIGNALS, False, True, level="family", weights=dict(NIC_2025.weights["class"]), recipe=recipe,
        )
        class_score = _combine(SIGNALS, False, True, level="family", recipe=recipe)
        assert abs(leaf - class_score) <= 1e-12
    finally:
        matching.set_active_config_key(previous)


def test_nco_family_group_combine_uses_restored_weights():
    previous = matching.get_active_config().id
    matching.set_active_config_key("nco_2015")
    try:
        recipe = capture_match_recipe()
        for level in ("family", "group"):
            table = recipe.level_weights[level]
            assert table["semantic"] == 0.15
            assert table["rerank"] == 0.35
            assert table["lexical"] == 0.35
            score = _combine(SIGNALS, False, True, level=level, recipe=recipe)
            names = ["semantic", "rerank", "lexical", "hierarchy"]
            total = sum(table[name] for name in names)
            expected = sum(table[name] * SIGNALS[name] for name in names) / total
            assert abs(score - expected) <= 1e-12
        assert nic_leaf_combine_weights() is None
        assert NCO_2015.id == "nco_2015"
    finally:
        matching.set_active_config_key(previous)


def test_nic_leaf_override_still_class_table(monkeypatch):
    previous = matching.get_active_config().id
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    try:
        got = nic_leaf_combine_weights()
        assert got == dict(NIC_2025.weights["class"])
        recipe = capture_match_recipe()
        assert dict(recipe.nic_leaf_weights) == dict(NIC_2025.weights["class"])
    finally:
        matching.set_active_config_key(previous)
