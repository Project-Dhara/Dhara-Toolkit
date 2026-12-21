"""LGD matching uses the same Directory.search cascade as lgd_explorer."""
from __future__ import annotations

from app.services.classification.lgd_matching import (
    match_lgd_values,
    reset_lgd_directory_cache,
)


def setup_function():
    reset_lgd_directory_cache()


def test_match_exact_name_autofills():
    # Prefer a single-code village so auto-fill stays true (Delhi is multi-code).
    matches = match_lgd_values(["Shahbad Daulatpur"])
    assert "Shahbad Daulatpur" in matches
    m = matches["Shahbad Daulatpur"]
    assert m["source"] == "lgd"
    assert m["lgd_code"] or m["code"]
    assert m["kind"] in {"exact name", "normalized name", "partial name", "code"}
    assert m.get("ambiguous") in (False, None)
    assert m["auto_fill"] is True
    assert m["confidence"] == "high"
    assert m["title"] or m["name_english"]


def test_match_by_code():
    # Pick a known code from a prior exact lookup so the test stays data-driven.
    seed = match_lgd_values(["Shahbad Daulatpur"])
    code = str(seed["Shahbad Daulatpur"]["code"])
    matches = match_lgd_values([code])
    assert code in matches
    assert matches[code]["kind"] == "code"
    assert matches[code]["auto_fill"] is True
    assert matches[code]["code"] == code


def test_match_skips_blanks_and_dedupes():
    matches = match_lgd_values(["", "  ", "Shahbad Daulatpur", "Shahbad Daulatpur"])
    assert list(matches.keys()) == ["Shahbad Daulatpur"]


def test_partial_name_sort_does_not_compare_dicts():
    # Multi-token / partial paths used to crash when sort compared record dicts.
    matches = match_lgd_values(["New Delhi", "South", "Ward"])
    assert isinstance(matches, dict)
    for value, m in matches.items():
        assert m.get("code") or m.get("lgd_code")
        assert m.get("kind")


def test_compound_vs_spaced_with_parenthetical_qualifier():
    """``Tehri Daulatpur`` must resolve to ``Tehri Daulat Pur (Un-Inhabited)``.

    General rules only: strip ``(...)`` for index variants + join adjacent
    tokens (``daulat``+``pur`` ↔ ``daulatpur``). No place-name hardcoding.
    """
    matches = match_lgd_values(["Tehri Daulatpur"])
    assert "Tehri Daulatpur" in matches
    m = matches["Tehri Daulatpur"]
    title = str(m.get("title") or m.get("name_english") or "")
    assert "Tehri Daulat Pur" in title
    assert m.get("code") or m.get("lgd_code")
    assert m["kind"] in {
        "normalized name",
        "partial name",
        "exact name",
        "fuzzy name",
        "similar name",
    }


def test_existing_exact_matches_still_preferred():
    matches = match_lgd_values(["Delhi", "Shahbad Daulatpur"])
    # Delhi also has a village with the same spelling — multi-code must not auto-fill.
    delhi = matches["Delhi"]
    if delhi.get("ambiguous"):
        assert delhi["auto_fill"] is False
        assert delhi["candidate_count"] >= 2
        assert len(delhi["candidates"]) >= 2
    else:
        assert delhi["kind"] in {"exact name", "normalized name", "code"}
        assert delhi["auto_fill"] is True
    assert "Shahbad Daulatpur" in matches["Shahbad Daulatpur"]["title"] or matches[
        "Shahbad Daulatpur"
    ]["title"] == "Shahbad Daulatpur"


def test_ambiguous_place_exposes_candidates_without_autofill():
    matches = match_lgd_values(["Narela", "Badarpur"])
    for name in ("Narela", "Badarpur"):
        assert name in matches
        m = matches[name]
        assert m["ambiguous"] is True
        assert m["auto_fill"] is False
        assert m["needs_manual_review"] is True
        assert m["candidate_count"] >= 2
        codes = {str(c["code"]) for c in m["candidates"]}
        assert len(codes) >= 2


def test_misspelled_state_names_fuzzy_match_unique_lgd_codes():
    """State labels may be misspelled; unique state hits still fill LGD codes."""
    cases = {
        "Maharastra": ("27", "Maharashtra"),
        "West Bangal": ("19", "West Bengal"),
        "Chattisgarh": ("22", "Chhattisgarh"),
        "Telengana": ("36", "Telangana"),
        "Uttrakhand": ("5", "Uttarakhand"),
        "Orissa": ("21", "Odisha"),
        "Pondicherry": ("34", "Puducherry"),
        "Uttaranchal": ("5", "Uttarakhand"),
        "NCT of Delhi": ("7", "Delhi"),
    }
    matches = match_lgd_values(list(cases))
    for raw, (code, title) in cases.items():
        assert raw in matches, raw
        m = matches[raw]
        assert m.get("entity_type") == "state", raw
        assert str(m.get("code") or m.get("lgd_code")) == code, raw
        assert title in str(m.get("title") or m.get("name_english") or "")
        assert m["auto_fill"] is True
        assert m.get("ambiguous") in (False, None)


def test_all_states_merged_without_duplicate_delhi():
    from app.services.classification.lgd_directory import Directory
    from app.services.classification.lgd_matching import get_lgd_directory

    reset_lgd_directory_cache()
    directory = get_lgd_directory()
    assert isinstance(directory, Directory)
    state_delhi = [
        e for e in directory.entities
        if e.get("entity_type") == "state" and str(e.get("lgd_code") or "") == "7"
    ]
    assert len(state_delhi) == 1
    # Other states from hierarchy_all_states.json are searchable.
    matches = match_lgd_values(["Bihar", "Maharashtra"])
    assert matches["Bihar"]["code"] == "10"
    assert matches["Bihar"]["entity_type"] == "state"
    assert matches["Maharashtra"]["entity_type"] == "state"
    assert matches["Maharashtra"]["auto_fill"] is True


def test_ndmc_alias_resolves_new_delhi_municipal_council():
    matches = match_lgd_values(["NDMC", "ndmc"])
    for key in ("NDMC", "ndmc"):
        assert key in matches
        m = matches[key]
        assert "New Delhi Municipal Council" in str(m.get("title") or m.get("name_english") or "")
        assert m["auto_fill"] is True
        assert m.get("ambiguous") in (False, None)


def test_delhi_cantt_alias_offers_cantonment_choices():
    matches = match_lgd_values(["Delhi cantt", "Delhi cant"])
    for key in ("Delhi cantt", "Delhi cant"):
        assert key in matches
        m = matches[key]
        titles = {
            str(c.get("title") or c.get("name_english") or "")
            for c in (m.get("candidates") or [])
        }
        assert any("Delhi Cantonment" == t for t in titles)
        assert any("Cantonment Board" in t for t in titles)
        assert m["ambiguous"] is True
        assert m["auto_fill"] is False
        assert m["needs_manual_review"] is True


def test_mcd_alias_offers_east_north_south_corporations():
    matches = match_lgd_values(["MCD", "Municipal Corporation of Delhi", "M.C.D."])
    for key in ("MCD", "Municipal Corporation of Delhi", "M.C.D."):
        assert key in matches
        m = matches[key]
        titles = {
            str(c.get("title") or c.get("name_english") or "")
            for c in (m.get("candidates") or [])
        }
        assert "East Delhi Municipal Corporation" in titles
        assert "North Delhi Municipal Corporation" in titles
        assert "South Delhi Municipal Corporation" in titles
        assert m["ambiguous"] is True
        assert m["auto_fill"] is False
        assert len(m["candidates"]) >= 3


def _candidate_titles(match: dict) -> set[str]:
    return {
        str(c.get("title") or c.get("name_english") or "")
        for c in (match.get("candidates") or [])
    } | {
        str(match.get("title") or match.get("name_english") or ""),
    }


def test_dotted_corporation_aliases_table10_4():
    """Sheet-style dotted abbrevs resolve to the correct Delhi corporations."""
    matches = match_lgd_values(["E.D.M.C", "EDMC", "S.D.M.C", "SDMC", "N.D.M.C", "NDMC"])

    for key in ("E.D.M.C", "EDMC"):
        assert key in matches
        titles = _candidate_titles(matches[key])
        assert "East Delhi Municipal Corporation" in titles

    for key in ("S.D.M.C", "SDMC"):
        assert key in matches
        titles = _candidate_titles(matches[key])
        assert "South Delhi Municipal Corporation" in titles

    assert "N.D.M.C" in matches
    north_titles = _candidate_titles(matches["N.D.M.C"])
    assert "North Delhi Municipal Corporation" in north_titles
    assert "New Delhi Municipal Council" not in north_titles

    assert "NDMC" in matches
    ndmc_titles = _candidate_titles(matches["NDMC"])
    assert "New Delhi Municipal Council" in ndmc_titles
    assert "North Delhi Municipal Corporation" not in ndmc_titles


def test_delhi_short_forms_prefer_districts_not_municipal_corps():
    """North/East/South must be Delhi districts, not NDMC/EDMC/SDMC local bodies."""
    matches = match_lgd_values(["North", "East", "South", "North East"])

    north = matches["North"]
    assert str(north.get("code") or north.get("lgd_code")) == "80"
    assert north.get("entity_type") == "district"
    assert str(north.get("title") or north.get("name_english")) == "North"
    assert north["auto_fill"] is True
    assert "Municipal Corporation" not in str(north.get("title") or "")

    east = matches["East"]
    assert str(east.get("code") or east.get("lgd_code")) == "78"
    assert east.get("entity_type") == "district"
    assert str(east.get("title") or east.get("name_english")) == "East"
    assert east["auto_fill"] is True

    south = matches["South"]
    assert str(south.get("code") or south.get("lgd_code")) == "83"
    assert south.get("entity_type") == "district"
    assert str(south.get("title") or south.get("name_english")) == "South"
    assert south["auto_fill"] is True

    ne = matches["North East"]
    assert str(ne.get("code") or ne.get("lgd_code")) == "81"
    assert ne.get("entity_type") == "district"
    assert str(ne.get("title") or ne.get("name_english")) == "North East"
    assert ne["auto_fill"] is True


# --- State / UT abbreviation autofill ---------------------------------------

_GATE_BATCH = ["TN", "UP", "WB", "MH", "GJ", "RJ", "KL", "PB"]


def _state_records():
    from app.services.classification.lgd_matching import get_lgd_directory

    directory = get_lgd_directory()
    return [
        e for e in directory.entities
        if str(e.get("entity_type") or "") == "state"
    ]


def _resolve_rule_attachment(alias: str, predicate):
    hits = [
        rec for rec in _state_records()
        if predicate(str(rec.get("name_english") or ""))
    ]
    assert len(hits) == 1, (
        f"abbrev rule {alias!r} must attach to exactly one state, got "
        f"{len(hits)}: {[h.get('name_english') for h in hits]}"
    )
    return hits[0]


def test_every_state_abbrev_rule_attaches_one_record_and_autofills():
    """Parametrize over the rule table (not attachments) so mismatches fail."""
    from app.services.classification.lgd_aliases import STATE_ABBREV_ALIAS_RULES

    for alias, predicate in STATE_ABBREV_ALIAS_RULES:
        record = _resolve_rule_attachment(alias, predicate)
        expected_code = str(record.get("lgd_code") or "")
        expected_name = str(record.get("name_english") or "")
        assert expected_code, alias

        batch = list(dict.fromkeys([alias, *_GATE_BATCH]))
        matches = match_lgd_values(batch)
        assert alias in matches, alias
        m = matches[alias]
        assert m.get("entity_type") == "state", alias
        assert str(m.get("code") or m.get("lgd_code")) == expected_code, alias
        assert expected_name in str(m.get("title") or m.get("name_english") or ""), alias
        assert m["auto_fill"] is True, alias
        assert m.get("kind") == "state abbrev", alias
        assert m.get("ambiguous") in (False, None), alias


def test_state_abbrev_case_and_dotted_variants_autofill_when_gate_passes():
    batch = ["tn", "Tn", "T.N.", "U.P.", "W.B.", "UP", "WB", "MH"]
    matches = match_lgd_values(batch)
    for key, code, name in (
        ("tn", "33", "Tamil Nadu"),
        ("Tn", "33", "Tamil Nadu"),
        ("T.N.", "33", "Tamil Nadu"),
        ("U.P.", "9", "Uttar Pradesh"),
        ("W.B.", "19", "West Bengal"),
    ):
        assert key in matches, key
        m = matches[key]
        assert str(m.get("code") or m.get("lgd_code")) == code, key
        assert name in str(m.get("title") or m.get("name_english") or ""), key
        assert m["auto_fill"] is True, key
        assert m.get("kind") == "state abbrev", key


def test_state_abbrev_gate_blocks_lone_or_short_batch_autofill():
    """match_lgd_values is API-reachable without the chip — gate must hold."""
    lone = match_lgd_values(["UP"])
    if "UP" in lone:
        assert lone["UP"].get("kind") != "state abbrev"

    # Three distinct abbrevs is below LGD_ABBREV_MIN_DISTINCT (4).
    short3 = match_lgd_values(["UP", "AS", "MP"])
    for key in ("UP", "AS", "MP"):
        if key in short3:
            assert short3[key].get("kind") != "state abbrev", key


def test_state_abbrev_as_mp_win_over_general_search_noise_when_gated():
    """Abbrev-first: AS/MP fill states even when search returns partial noise."""
    from app.services.classification.lgd_matching import get_lgd_directory

    directory = get_lgd_directory()
    as_search = directory.search("AS")
    assert (as_search.get("matches") or []), "precondition: AS has general search noise"
    assert as_search.get("kind") != "state abbrev"

    batch = ["AS", "MP", "TN", "UP", "WB", "MH"]
    matches = match_lgd_values(batch)
    assert matches["AS"]["auto_fill"] is True
    assert matches["AS"]["entity_type"] == "state"
    assert str(matches["AS"].get("code") or matches["AS"].get("lgd_code")) == "18"
    assert "Assam" in str(matches["AS"].get("title") or matches["AS"].get("name_english") or "")
    assert matches["MP"]["auto_fill"] is True
    assert str(matches["MP"].get("code") or matches["MP"].get("lgd_code")) == "23"
    assert "Madhya Pradesh" in str(
        matches["MP"].get("title") or matches["MP"].get("name_english") or ""
    )


def test_skipped_abbrev_tokens_no_new_autofill_vs_baseline():
    """OR/CH/… must not gain abbrev-path autofill; allow unrelated general hits."""
    from app.services.classification import lgd_aliases
    from app.services.classification.lgd_aliases import SKIPPED_STATE_ABBREV_TOKENS

    tokens = [t.upper() if len(t) <= 3 else t for t in sorted(SKIPPED_STATE_ABBREV_TOKENS)]
    # Gate-passing batch of shipped abbrevs plus skipped tokens.
    batch = tokens + _GATE_BATCH

    baseline_flag = lgd_aliases.ENABLE_STATE_ABBREV_ALIASES
    try:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = False
        reset_lgd_directory_cache()
        baseline = match_lgd_values(batch)

        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = True
        reset_lgd_directory_cache()
        current = match_lgd_values(batch)
    finally:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = baseline_flag
        reset_lgd_directory_cache()

    for raw in tokens:
        key = raw if raw in current or raw in baseline else raw.upper()
        # Normalize key to whatever match_lgd used
        b = baseline.get(raw) or baseline.get(raw.upper()) or baseline.get(raw.lower())
        c = current.get(raw) or current.get(raw.upper()) or current.get(raw.lower())
        b_fill = bool(b and b.get("auto_fill"))
        c_fill = bool(c and c.get("auto_fill"))
        b_code = str((b or {}).get("code") or (b or {}).get("lgd_code") or "")
        c_code = str((c or {}).get("code") or (c or {}).get("lgd_code") or "")
        b_kind = (b or {}).get("kind")
        c_kind = (c or {}).get("kind")
        assert c_kind != "state abbrev", raw
        assert c_fill == b_fill, (raw, b_fill, c_fill)
        if b_fill:
            assert c_code == b_code, (raw, b_code, c_code)


def test_multiword_labels_no_new_state_autofill_from_abbrev_index():
    from app.services.classification import lgd_aliases

    labels = ["Up Nagar", "Ar Rahman"]
    batch = labels + _GATE_BATCH
    baseline_flag = lgd_aliases.ENABLE_STATE_ABBREV_ALIASES
    try:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = False
        reset_lgd_directory_cache()
        baseline = match_lgd_values(batch)

        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = True
        reset_lgd_directory_cache()
        current = match_lgd_values(batch)
    finally:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = baseline_flag
        reset_lgd_directory_cache()

    for label in labels:
        b = baseline.get(label)
        c = current.get(label)
        assert (c or {}).get("kind") != "state abbrev", label
        assert bool(c and c.get("auto_fill")) == bool(b and b.get("auto_fill")), label
        if b and b.get("auto_fill"):
            assert str(c.get("code") or c.get("lgd_code")) == str(
                b.get("code") or b.get("lgd_code")
            ), label


def test_dotted_non_abbrev_a_s_no_new_autofill_in_non_gate_batch():
    """A.S. compacts to as; without gate it must not invent Assam."""
    matches = match_lgd_values(["A.S."])
    if "A.S." in matches:
        assert matches["A.S."].get("kind") != "state abbrev"
        # Non-gate batch: must not be abbrev-path Assam autofill
        if matches["A.S."].get("auto_fill"):
            assert "Assam" not in str(
                matches["A.S."].get("title") or matches["A.S."].get("name_english") or ""
            ) or matches["A.S."].get("kind") != "state abbrev"


def test_numbered_state_labels_autofill_official_codes():
    jammu = match_lgd_values(["10. Jammu & Kashmir"])["10. Jammu & Kashmir"]
    assert jammu.get("entity_type") == "state"
    assert str(jammu.get("code") or jammu.get("lgd_code")) == "1"
    assert "Jammu And Kashmir" in str(jammu.get("title") or jammu.get("name_english") or "")
    assert jammu["auto_fill"] is True
    assert jammu.get("ambiguous") in (False, None)

    andhra = match_lgd_values(["1. Andhra Pradesh"])["1. Andhra Pradesh"]
    assert andhra.get("entity_type") == "state"
    assert str(andhra.get("code") or andhra.get("lgd_code")) == "28"
    assert andhra["auto_fill"] is True


def test_historical_dadra_daman_names_autofill_merged_ut():
    cases = [
        "Dadra and Nagar Haveli",
        "Dadra & Nagar Haveli",
        "Daman and Diu",
        "Daman & Diu",
    ]
    matches = match_lgd_values(cases)
    for raw in cases:
        assert raw in matches, raw
        m = matches[raw]
        assert m.get("entity_type") == "state", raw
        assert str(m.get("code") or m.get("lgd_code")) == "38", raw
        assert "Dadra And Nagar Haveli And Daman And Diu" in str(
            m.get("title") or m.get("name_english") or ""
        )
        assert m["auto_fill"] is True, raw
        assert m.get("ambiguous") in (False, None), raw


def test_all_india_stays_unmatched():
    matches = match_lgd_values(["All India"])
    assert "All India" not in matches


def test_kill_switch_disables_state_abbrev_autofill():
    from app.services.classification import lgd_aliases

    batch = list(_GATE_BATCH)
    baseline_flag = lgd_aliases.ENABLE_STATE_ABBREV_ALIASES
    try:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = False
        reset_lgd_directory_cache()
        matches = match_lgd_values(batch)
        for key in batch:
            if key in matches:
                assert matches[key].get("kind") != "state abbrev", key
    finally:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = baseline_flag
        reset_lgd_directory_cache()

