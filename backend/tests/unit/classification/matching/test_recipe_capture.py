"""Recipe capture stays request-scoped and does not change current limits."""
from app.services.classification.match_recipe import capture_match_recipe
from app.services.classification import nco_matching as matching
from app.services.classification import nco_pipeline as pipe
from app.services.classification.standard_config import NIC_2025, NCO_2015


def test_capture_records_current_shared_limits_and_weights():
    previous = matching.get_active_config().id
    try:
        matching.set_active_config_key("nco_2015")
        recipe = capture_match_recipe()
        assert recipe.config_key == "nco_2015"
        assert recipe.fuzzy_k == pipe._NCO_FUZZY_K == 10
        assert recipe.bm25_k == pipe._NCO_BM25_K == 10
        assert recipe.phrase_k == pipe._NCO_PHRASE_K == 10
        assert recipe.semantic_k == pipe._NCO_SEMANTIC_K == 10
        assert recipe.shortlist == pipe._NCO_SHORTLIST == 25
        assert recipe.level_weights["family"]["semantic"] == 0.15
        assert recipe.level_weights["family"]["lexical"] == 0.35
        assert recipe.level_weights["group"]["semantic"] == 0.15
        assert recipe.level_weights["group"]["lexical"] == 0.35
        assert recipe.occupation_title_bonus is True
        assert recipe.nic_filters is False
        assert recipe.suggest_chip_floors is False
        assert recipe.retrieval_ablation == "hybrid"
        assert recipe.nic_leaf_weights is None
    finally:
        matching.set_active_config_key(previous)


def test_capture_nic_recipe_keeps_current_nic_gates(monkeypatch):
    previous = matching.get_active_config().id
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )
    try:
        recipe = capture_match_recipe()
        assert recipe.config_key == "nic_2025"
        assert recipe.nic_filters is True
        assert recipe.activity_conflict is True
        assert recipe.suggest_chip_floors is True
        assert recipe.occupation_title_bonus is False
        assert recipe.nic_leaf_weights is not None
        assert recipe.nic_leaf_weights["semantic"] == NIC_2025.weights["class"]["semantic"]
        assert recipe.level_weights["family"]["semantic"] == 0.08
        assert recipe.level_weights["family"]["lexical"] == 0.42
        assert recipe.level_weights["group"]["semantic"] == 0.08
        assert recipe.level_weights["subdivision"]["semantic"] == 0.10
        assert recipe.level_weights["division"]["lexical"] == 0.40
        assert recipe.suggest_config is NIC_2025
        assert recipe.fuzzy_k == pipe._FUZZY_K == 25
        assert recipe.bm25_k == pipe._BM25_K == 25
        assert recipe.phrase_k == pipe._PHRASE_K == 25
        assert recipe.semantic_k == pipe._SEMANTIC_K == 25
        assert recipe.shortlist == pipe._SHORTLIST == 50
        assert pipe._REVIEW_HIERARCHY_K == 20
    finally:
        matching.set_active_config_key(previous)


def test_mid_match_global_switch_keeps_captured_recipe(monkeypatch):
    previous = matching.get_active_config().id
    matching.set_active_config_key("nco_2015")
    recipe = capture_match_recipe()
    seen = []

    original_retrieve = pipe._retrieve
    original_score = pipe._score_pool
    original_finalize = pipe.finalize_review_pick_list

    def retrieve(index, normalized, query_tokens, recipe_arg):
        matching.set_active_config_key("nic_2025")
        seen.append(("retrieve", recipe_arg.config_key, recipe_arg.shortlist, recipe_arg.semantic_k))
        return original_retrieve(index, normalized, query_tokens, recipe_arg)

    def score_pool(*args, **kwargs):
        recipe_arg = args[9] if len(args) > 9 else kwargs.get("recipe")
        seen.append(("score", recipe_arg.config_key, recipe_arg.level_weights["family"]["semantic"]))
        return original_score(*args, **kwargs)

    finalize_calls = []

    def finalize(result, scored_pool=None, *, limit=pipe._REVIEW_ALT_LIMIT, recipe=None):
        finalize_calls.append(None if recipe is None else recipe.config_key)
        matching.set_active_config_key("nic_2025")
        return original_finalize(result, scored_pool=scored_pool, limit=limit, recipe=recipe)

    monkeypatch.setattr(pipe, "_retrieve", retrieve)
    monkeypatch.setattr(pipe, "_score_pool", score_pool)
    monkeypatch.setattr(pipe, "finalize_review_pick_list", finalize)
    try:
        rows = [{
            "nco_code": "2512.0204",
            "occupation_title": "Software Developer Application",
            "family_code": "2512",
            "family_title": "Software Developers",
            "group_code": "251",
            "group_title": "Software and Applications Developers and Analysts",
            "subdivision_code": "25",
            "subdivision_title": "Information and Communications Technology Professionals",
            "division_code": "2",
            "division_title": "Professionals",
        }]
        index = pipe.build_index(rows)
        result = pipe.classify_occupation("software developr", index, recipe=recipe)
        second = pipe.finalize_review_pick_list(result, recipe=recipe)
        assert result is not None
        assert second is not None
        assert seen
        assert all(item[1] == "nco_2015" for item in seen)
        assert all(call == "nco_2015" for call in finalize_calls)
        assert recipe.config_key == "nco_2015"
        assert NCO_2015.id == "nco_2015"
    finally:
        matching.set_active_config_key(previous)
