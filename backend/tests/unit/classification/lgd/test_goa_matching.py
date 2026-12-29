"""Goa is matchable down to villages, without changing how Delhi matches."""
from __future__ import annotations

from app.services.classification.lgd_matching import (
    get_lgd_directory,
    match_lgd_values,
    reset_lgd_directory_cache,
)


def setup_function():
    reset_lgd_directory_cache()


def _code(match: dict) -> str:
    return str(match.get("code") or match.get("lgd_code"))


def test_goa_state_comes_from_its_detailed_file_once():
    directory = get_lgd_directory()
    goa = [e for e in directory.entities if e["entity_type"] == "state" and e["lgd_code"] == "30"]
    assert len(goa) == 1
    villages = [
        e for e in directory.entities
        if e["entity_type"] == "village" and (e.get("hierarchy_parts") or {}).get("state") == "Goa"
    ]
    assert len(villages) == 429


def test_goa_districts_resolve_with_codes():
    matches = match_lgd_values(["North Goa", "South Goa", "Kushavati", "Goa"])
    assert (matches["North Goa"]["entity_type"], _code(matches["North Goa"])) == ("district", "551")
    assert (matches["South Goa"]["entity_type"], _code(matches["South Goa"])) == ("district", "552")
    assert (matches["Kushavati"]["entity_type"], _code(matches["Kushavati"])) == ("district", "793")
    assert (matches["Goa"]["entity_type"], _code(matches["Goa"])) == ("state", "30")
    assert all(m["auto_fill"] for m in matches.values())


def test_goa_village_autofills_with_its_hierarchy():
    m = match_lgd_values(["Agonda"])["Agonda"]
    assert m["entity_type"] == "village" and _code(m) == "627023"
    assert m["auto_fill"] is True
    assert m["hierarchy"] == "Canacona(Sub-District) / Kushavati(District) / Goa(State)"


def test_repeated_goa_village_names_need_review():
    for name in ("Navelim", "Camurlim"):
        m = match_lgd_values([name])[name]
        assert m["ambiguous"] is True, name
        assert m["auto_fill"] is False, name
        assert all("Goa(State)" in str(c.get("hierarchy")) for c in m["candidates"]), name


def test_unmapped_goa_village_has_no_census_code_indexed():
    directory = get_lgd_directory()
    assert directory.by_code("0") == []
    m = match_lgd_values(["924816"])["924816"]
    assert m["kind"] == "code" and m["title"] == "Chaudi"


def test_delhi_short_forms_still_win_over_goa_districts():
    matches = match_lgd_values(["North", "South"])
    assert _code(matches["North"]) == "80"
    assert _code(matches["South"]) == "83"
