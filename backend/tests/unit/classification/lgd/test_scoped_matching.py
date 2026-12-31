"""Matching within chosen states: search filter, auto-detect, tie-breakers, route."""
from __future__ import annotations

import asyncio
from pathlib import Path

import pytest

from app.services.classification import lgd_matching
from app.services.classification.lgd_directory import Directory
from app.services.classification.lgd_matching import (
    detect_states,
    match_lgd_column,
    match_lgd_values,
    normalize_scope,
)


def _village(code: str, name: str) -> dict:
    return {"entity_type": "village", "village_lgd_code": code, "village_name_english": name}


def _sub(code: str, name: str, villages: list[dict]) -> dict:
    return {
        "entity_type": "sub_district",
        "sub_district_lgd_code": code,
        "sub_district_name_english": name,
        "villages": villages,
    }


def _district(code: str, name: str, subs: list[dict]) -> dict:
    return {
        "entity_type": "district",
        "district_lgd_code": code,
        "district_name_english": name,
        "sub_districts": subs,
    }


def _state(code: str, name: str, districts: list[dict]) -> dict:
    return {
        "entity_type": "state",
        "state_lgd_code": code,
        "state_name_english": name,
        "districts": districts,
    }


ALPHA = _state("1", "Alpha", [
    _district("11", "Riverside", [_sub("111", "Hilltop", [
        _village("1001", "Rampur"),
        _village("1002", "Sundar Nagar"),
        _village("1003", "Oakwood"),
        _village("1004", "Maple"),
        _village("1005", "Beta"),
    ])]),
    _district("12", "Lakeside", [_sub("121", "Lakeside", [_village("1201", "Pine")])]),
    _district("13", "Hillcrest", [_sub("131", "Crest", [_village("1301", "Cedar")])]),
])
BETA = _state("2", "Beta", [
    _district("21", "Bayview", [_sub("211", "Harbour", [
        _village("2001", "Rampur"),
        _village("2002", "Sundar"),
        _village("2003", "Elm"),
    ])]),
])
GAMMA = _state("3", "Gamma", [])  # top-level only, like states_index entries


@pytest.fixture
def directory(monkeypatch):
    built = Directory({"revenue": [ALPHA, BETA, GAMMA]}, Path("synthetic"))
    monkeypatch.setattr(lgd_matching, "_directory", built)
    return built


def test_every_record_knows_its_state(directory):
    by_code = {r["lgd_code"]: r for r in directory.entities}
    assert by_code["1001"]["state_code"] == "1"
    assert by_code["2001"]["state_code"] == "2"
    assert by_code["1"]["state_code"] == "1"


def test_scope_filters_each_stage_before_it_decides(directory):
    # "Sundar" is an exact village name in Beta; within Alpha only the
    # partial "Sundar Nagar" exists, and it wins there.
    assert directory.search("Sundar")["matches"][0]["lgd_code"] == "2002"
    scoped = directory.search("Sundar", states=frozenset({"1"}))
    assert scoped["kind"] == "partial name"
    assert [m["lgd_code"] for m in scoped["matches"]] == ["1002"]
    assert directory.search("Elm", states=frozenset({"1"}))["total"] == 0
    # State/UT nodes are always in scope.
    assert directory.search("Gamma", states=frozenset({"1"}))["matches"][0]["lgd_code"] == "3"


def test_auto_scope_detects_one_state_and_rematches_within_it(directory):
    values = ["Oakwood", "Maple", "Pine", "Riverside", "Rampur"]
    assert match_lgd_values(values)["Rampur"]["ambiguous"] is True
    result = match_lgd_column(values)
    scope = result["scope"]
    assert scope["mode"] == "auto" and scope["states"] == ["1"]
    assert scope["summary"] == "Auto: Alpha (4 of 4 clear matches)"
    # Villages count half: 3 x 0.5 + district 1.0; "Rampur" is in both states, no vote.
    assert scope["detected"] == {"votes": 4, "weights": {"1": 2.5}}
    rampur = result["matches"]["Rampur"]
    assert rampur["lgd_code"] == "1001" and rampur["auto_fill"] and not rampur["ambiguous"]
    assert [s["code"] for s in result["available_states"]] == ["1", "2"]


def test_auto_scope_spans_states_or_falls_back_to_all(directory):
    mixed = match_lgd_column(["Oakwood", "Maple", "Elm", "Bayview", "Riverside"])["scope"]
    assert mixed["states"] == ["1", "2"] and mixed["state_names"] == ["Alpha", "Beta"]
    few = match_lgd_column(["Oakwood", "Elm"])["scope"]
    assert few["states"] is None
    assert few["summary"] == "Auto: all states (only 2 clear match(es))"


def test_explicit_scopes(directory):
    alpha = match_lgd_column(["Rampur", "Elm"], {"mode": "states", "states": ["01"]})
    assert alpha["scope"]["states"] == ["1"] and "detected" not in alpha["scope"]
    assert alpha["matches"]["Rampur"]["lgd_code"] == "1001"
    assert "Elm" not in alpha["matches"]
    everywhere = match_lgd_column(["Rampur"], {"mode": "all"})
    assert everywhere["scope"]["summary"] == "All states"
    assert everywhere["matches"]["Rampur"]["ambiguous"] is True


def test_normalize_scope_defaults_to_auto():
    assert normalize_scope(None) == {"mode": "auto", "states": []}
    assert normalize_scope({"mode": "states", "states": []}) == {"mode": "auto", "states": []}
    assert normalize_scope({"mode": "STATES", "states": ["30", "07", "7"]}) == {
        "mode": "states", "states": ["7", "30"],
    }
    assert normalize_scope({"mode": "nonsense"})["mode"] == "auto"


def test_column_type_settles_a_name_shared_by_two_levels(directory):
    # "Lakeside" is both a district and a sub-district; the column is districts.
    values = ["Riverside", "Bayview", "Hillcrest", "Lakeside"]
    lakeside = match_lgd_column(values, {"mode": "all"})["matches"]["Lakeside"]
    assert lakeside["entity_type"] == "district" and lakeside["lgd_code"] == "12"
    assert lakeside["resolved_by"] == "column type: district" and lakeside["auto_fill"]
    assert [c["lgd_code"] for c in lakeside["alternates"]] == ["121"]
    # Alone, with no column to go by, it stays for review.
    assert match_lgd_column(["Lakeside"], {"mode": "all"})["matches"]["Lakeside"]["ambiguous"]


def test_state_first_when_a_state_shares_its_name(directory):
    beta = match_lgd_column(["Beta"], {"mode": "all"})["matches"]["Beta"]
    assert beta["entity_type"] == "state" and beta["lgd_code"] == "2"
    assert beta["resolved_by"] == "state first" and beta["auto_fill"]


def test_aggregate_labels_are_never_matched(directory):
    out = match_lgd_values(["India", "Grand Total", "All India", "Total", "Oakwood"])
    assert list(out) == ["Oakwood"]


def test_detect_states_ignores_loose_and_crowded_matches():
    crowded = {
        "x": {"kind": "exact name", "candidates": [
            {"entity_type": "village", "state_code": "1"} for _ in range(30)
        ]},
        "y": {"kind": "fuzzy name", "candidates": [{"entity_type": "district", "state_code": "1"}]},
    }
    assert detect_states(crowded)["votes"] == 0


# -- route ----------------------------------------------------------------

def _post(values, scope=None):
    from app.api.routes.catalogue_standards import match_lgd
    from app.schemas.catalogue import MatchLgdRequest

    body = MatchLgdRequest(values=values, **({"scope": scope} if scope is not None else {}))
    return asyncio.run(match_lgd(body, user_email="tester@example.com"))


def test_route_keeps_its_old_shape_without_scope(directory):
    out = _post(["Oakwood"])
    assert set(out) == {"matches", "llm_used"}
    assert out["matches"]["Oakwood"]["lgd_code"] == "1003"


def test_route_with_scope_reports_it(directory):
    out = _post(["Rampur", "Elm"], {"mode": "states", "states": ["2"]})
    assert set(out) == {"matches", "scope", "available_states", "llm_used"}
    assert out["scope"]["states"] == ["2"]
    assert out["matches"]["Rampur"]["lgd_code"] == "2001"


def test_auto_keeps_a_value_that_clearly_sits_outside_the_detected_state(directory):
    # Alpha holds 80% of the votes; "Bayview" is clearly Beta's district.
    values = ["Oakwood", "Maple", "Pine", "Cedar", "Riverside", "Hillcrest", "Bayview"]
    result = match_lgd_column(values)
    assert result["scope"]["states"] == ["1"]
    assert result["scope"]["matched_outside"] == ["Bayview"]
    assert result["scope"]["summary"].endswith("1 value(s) matched in their own state")
    assert result["matches"]["Bayview"]["lgd_code"] == "21"
