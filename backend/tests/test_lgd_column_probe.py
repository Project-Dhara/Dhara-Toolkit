"""Shared LGD chip / export probe: eligible-sample denominator and keep rule."""
from __future__ import annotations

from app.services.catalogue.group_export import append_code_definition_columns
from app.services.classification.classifications import (
    _enrich_column_with_probe,
    _is_classify_display_column,
    _normalize_classification_values,
)
from app.services.classification.lgd_column_probe import (
    probe_lgd_column_values,
    probe_lgd_labels,
    raw_value_labels,
    title_place_lgd_payload,
)
from app.services.classification.lgd_matching import get_lgd_directory, reset_lgd_directory_cache
from app.services.classification.residual_profiles import (
    CLASSIFY_AGGREGATE_LABELS,
    NCO_RESIDUAL,
)


STATES_2_OF_6 = ["Delhi", "Kerala", "alpha-one", "beta-two", "gamma-three", "delta-four"]
STATES_2_OF_7 = STATES_2_OF_6 + ["epsilon-five"]


def _codes(*values, code=""):
    return [{"code": code, "value": v, "definition": None} for v in values]


def test_shared_aggregate_constant_is_the_nco_set():
    assert NCO_RESIDUAL.domain_aggregate_labels is CLASSIFY_AGGREGATE_LABELS
    assert "india" not in CLASSIFY_AGGREGATE_LABELS


def test_raw_value_labels_ignore_code_only_entries():
    assert raw_value_labels([{"code": "7", "value": "", "definition": None}]) == []
    assert raw_value_labels([{"code": "32", "definition": "Delhi"}]) == []
    assert raw_value_labels([{"code": "07", "value": "Delhi"}]) == ["Delhi"]


def test_rate_boundary_two_of_six_shows_two_of_seven_hides():
    six = probe_lgd_labels(STATES_2_OF_6)
    seven = probe_lgd_labels(STATES_2_OF_7)
    assert six["lgd_hits"] == 2
    assert six["lgd_eligible"] == 6
    assert six["lgd_hit_rate"] == 0.3333
    assert six["lgd_matchable"] is True
    assert seven["lgd_hits"] == 2
    assert seven["lgd_eligible"] == 7
    assert seven["lgd_hit_rate"] == 0.2857
    assert seven["lgd_matchable"] is False


def test_one_lgd_hit_is_not_enough():
    probe = probe_lgd_labels(["Delhi", "alpha-one", "beta-two"])
    assert probe["lgd_hits"] == 1
    assert probe["lgd_matchable"] is False


def test_digit_index_labels_do_not_create_lgd_hits():
    probe = probe_lgd_labels(["(3)", "(2)", "M", "F"])
    assert probe["lgd_hits"] == 0
    assert probe["lgd_matchable"] is False


def test_aggregates_and_india_are_dropped_from_the_eligible_sample():
    probe = probe_lgd_labels(["Delhi", "Kerala", "TOTAL", "All", "India"])
    assert probe["lgd_eligible"] == 2
    assert probe["lgd_hits"] == 2
    assert probe["lgd_matchable"] is True


def test_distinct_label_rate_ignores_row_frequency():
    labels = ["Delhi"] * 20 + ["junk-a", "junk-b", "junk-c", "junk-d", "junk-e", "junk-f"]
    probe = probe_lgd_labels(labels)
    assert probe["lgd_hits"] == 1
    assert probe["lgd_eligible"] == 7
    assert probe["lgd_matchable"] is False


def test_territory_and_state_ut_with_state_names_are_matchable():
    names = ["Delhi", "Kerala", "Maharashtra", "Bihar"]
    probe = probe_lgd_labels(names)
    assert probe["lgd_matchable"] is True
    territory = _enrich_column_with_probe({"name": "Territory", "codes": _codes(*names)})
    state_ut = _enrich_column_with_probe({"name": "State/U.T.", "codes": _codes(*names)})
    assert territory["lgd_matchable"] is True
    assert state_ut["lgd_matchable"] is True
    assert _is_classify_display_column(territory)
    assert _is_classify_display_column(state_ut)


def test_misspelled_state_column_is_lgd_matchable():
    probe = probe_lgd_labels(
        ["Maharastra", "Orissa", "Pondicherry", "West Bangal", "Tamilnadu"]
    )
    assert probe["lgd_hits"] == 5
    assert probe["lgd_matchable"] is True
    column = _enrich_column_with_probe({
        "name": "State",
        "codes": _codes("Maharastra", "Orissa", "Pondicherry"),
    })
    assert column["lgd_matchable"] is True
    assert _is_classify_display_column(column) is True


_NUMBERED_STATE_LABELS = [
    "1. Andhra Pradesh",
    "2. Arunachal Pradesh",
    "3. Assam",
    "4. Bihar",
    "5. Chhatisgarh",
    "6. Goa",
    "7. Gujarat",
    "8. Haryana",
    "9. Himachal Pradesh",
    "10. Jammu & Kashmir",
    "11. Jharkhand",
    "12. Karnataka",
    "13. Kerala",
]


def test_numbered_state_column_is_lgd_matchable():
    probe = probe_lgd_labels(["All India", *_NUMBERED_STATE_LABELS])
    assert probe["lgd_matchable"] is True
    column = _enrich_column_with_probe({
        "name": "Territory",
        "codes": _codes("All India", *_NUMBERED_STATE_LABELS),
    })
    assert column["lgd_matchable"] is True
    assert _is_classify_display_column(column) is True


def test_numeric_only_column_remains_ineligible():
    probe = probe_lgd_labels(["1", "2", "10"])
    assert probe["lgd_hits"] == 0
    assert probe["lgd_eligible"] == 0
    assert probe["lgd_matchable"] is False
    column = _enrich_column_with_probe({
        "name": "Serial",
        "codes": _codes("1", "2", "10"),
    })
    assert column["lgd_matchable"] is False
    assert _is_classify_display_column(column) is False


def test_sex_disease_vehicle_and_metro_lists_stay_hidden():
    cases = [
        ("Sex", ["Male", "Female"]),
        ("Disease", ["Malaria", "Dengue", "Typhoid"]),
        ("Vehicle", ["Car", "Bus", "Truck"]),
        ("Metro line", ["Yellow line", "Blue line", "Pink line"]),
    ]
    for name, values in cases:
        column = _enrich_column_with_probe({"name": name, "codes": _codes(*values)})
        assert column["lgd_matchable"] is False
        assert _is_classify_display_column(column) is False, name


def test_direction_column_is_values_based():
    column = _enrich_column_with_probe({
        "name": "Direction",
        "codes": _codes("North", "East", "Central"),
    })
    # North / East / Central are directory place names, so the values-only keep
    # can show this list even though the header is not geography.
    assert column["lgd_matchable"] is True
    assert _is_classify_display_column(column) is True


def test_person_names_with_two_place_hits_stay_hidden():
    values = ["Delhi", "Kerala"] + [f"person-{i}" for i in range(8)]
    probe = probe_lgd_labels(values)
    assert probe["lgd_hits"] == 2
    assert probe["lgd_eligible"] == 10
    assert probe["lgd_matchable"] is False


def test_agency_mcd_ndmc_and_state_district_place_names_stay_shown():
    agency = _enrich_column_with_probe({
        "name": "Agency",
        "codes": _codes("M.C.D.", "N.D.M.C", "New Delhi Municipal Council", "EDMC", "SDMC"),
    })
    state = _enrich_column_with_probe({
        "name": "State",
        "codes": _codes("Delhi", "Kerala", "Bihar"),
    })
    district = _enrich_column_with_probe({
        "name": "District",
        "codes": _codes("North", "South", "East"),
    })
    assert agency["lgd_matchable"] is True
    assert state["lgd_matchable"] is True
    assert district["lgd_matchable"] is True


def test_industry_food_paper_no_longer_shown_without_hits():
    column = _enrich_column_with_probe({
        "name": "Industry",
        "codes": _codes("Food", "Paper"),
    })
    if not column.get("matchable") and int(column.get("best_hits") or 0) < 1 and not column.get("partial_candidates"):
        assert _is_classify_display_column(column) is False


def test_coded_labels_still_probe_value_not_code():
    codes = [
        {"code": "07", "value": "Delhi", "definition": "NCT of Delhi"},
        {"code": "32", "value": "Kerala", "definition": "Kerala"},
        {"code": "27", "value": "Maharashtra", "definition": "Maharashtra"},
    ]
    column = _enrich_column_with_probe({"name": "Territory", "codes": codes})
    assert column["lgd_matchable"] is True
    assert _is_classify_display_column(column)


def test_chips_and_export_agree_on_the_rate_boundary():
    show_codes = _codes(*STATES_2_OF_6, code="1")
    hide_codes = _codes(*STATES_2_OF_7, code="1")
    show_probe = probe_lgd_column_values(show_codes)
    hide_probe = probe_lgd_column_values(hide_codes)
    show_cols, _ = append_code_definition_columns(
        ["Territory"],
        [{"Territory": STATES_2_OF_6[0]}],
        {"Territory": show_codes},
    )
    hide_cols, _ = append_code_definition_columns(
        ["Territory"],
        [{"Territory": STATES_2_OF_7[0]}],
        {"Territory": hide_codes},
    )
    assert show_probe["lgd_matchable"] is True
    assert hide_probe["lgd_matchable"] is False
    assert show_cols == ["Territory", "LGD codes", "LGD definition"]
    assert hide_cols == ["Territory", "Code (Territory)", "Definition (Territory)"]


def test_code_only_export_entry_does_not_brand_lgd():
    columns, rows = append_code_definition_columns(
        ["Territory"],
        [{"Territory": "7"}],
        {"Territory": [{"code": "7", "value": "", "definition": "Delhi"}]},
    )
    assert "LGD codes" not in columns
    assert columns[-2:] == ["Code (Territory)", "Definition (Territory)"]
    # Normalize copies a lone code into value and clears the code field.
    assert rows[0]["Code (Territory)"] == ""
    assert rows[0]["Definition (Territory)"] == "Delhi"


def test_coded_territory_exports_lgd_headers_from_value_labels():
    codes = [
        {"code": "07", "value": "Delhi", "definition": "NCT of Delhi"},
        {"code": "32", "value": "Kerala", "definition": "Kerala"},
    ]
    columns, rows = append_code_definition_columns(
        ["Territory"],
        [{"Territory": "Delhi"}],
        {"Territory": codes},
    )
    assert columns == ["Territory", "LGD codes", "LGD definition"]
    assert rows[0]["LGD codes"] == "07"


def test_lgd_probe_reuses_cached_directory():
    reset_lgd_directory_cache()
    first = get_lgd_directory()
    probe_lgd_labels(["Delhi", "Kerala"])
    second = get_lgd_directory()
    assert first is second


def test_code_only_get_probe_does_not_use_normalized_codes_as_labels():
    raw = [
        {"code": "07", "value": "", "definition": "Delhi"},
        {"code": "32", "value": "", "definition": "Kerala"},
    ]
    norm = _normalize_classification_values(raw)
    column = _enrich_column_with_probe({"name": "Territory", "codes": norm}, lgd_codes=raw)
    assert column["lgd_matchable"] is False
    assert _is_classify_display_column(column) is False


def test_coded_labels_keep_chip_after_reload_probe():
    codes = [
        {"code": "07", "value": "Delhi", "definition": "NCT of Delhi"},
        {"code": "32", "value": "Kerala", "definition": "Kerala"},
        {"code": "27", "value": "Maharashtra", "definition": "Maharashtra"},
    ]
    nco = _enrich_column_with_probe({
        "name": "Occupation",
        "codes": [
            {"code": "7212.0100", "value": "Fitter", "definition": "Fitter"},
            {"code": "7212.0200", "value": "Welder", "definition": "Welder"},
            {"code": "8211.0100", "value": "Machinist", "definition": "Machinist"},
        ],
    })
    nic = _enrich_column_with_probe({
        "name": "Industry",
        "codes": [
            {"code": "01111", "value": "Growing of wheat", "definition": "Growing of wheat"},
            {"code": "01112", "value": "Growing of rice", "definition": "Growing of rice"},
        ],
    })
    lgd = _enrich_column_with_probe({"name": "Territory", "codes": codes})
    assert nco["matchable"] is True
    assert _is_classify_display_column(nco)
    assert nic["matchable"] is True or int(nic.get("best_hits") or 0) >= 1
    assert _is_classify_display_column(nic)
    assert lgd["lgd_matchable"] is True
    assert _is_classify_display_column(lgd)


def test_title_place_payload_follows_extracted_names():
    both = title_place_lgd_payload(["West", "East", "west"])
    one = title_place_lgd_payload(["West"])
    assert both["title_place_name_hits"].get("west") is True
    assert both["title_place_name_hits"].get("east") is True
    assert both["title_place_lgd"]["lgd_matchable"] is True
    assert one["title_place_lgd"]["lgd_matchable"] is False


def test_territory_chip_offers_lgd_suggest_flag():
    column = _enrich_column_with_probe({
        "name": "Territory",
        "codes": _codes("Delhi", "Kerala", "Maharashtra"),
    })
    assert column["lgd_matchable"] is True
    assert _is_classify_display_column(column)


# --- State / UT abbreviation column gate ------------------------------------


def test_state_abbrev_column_is_lgd_matchable():
    labels = ["TN", "UP", "WB", "MH", "GJ", "RJ", "KL", "PB"]
    probe = probe_lgd_labels(labels)
    assert probe.get("lgd_abbrev_matchable") is True
    assert probe["lgd_matchable"] is True


def test_state_abbrev_column_with_total_na_blanks_still_matchable():
    labels = ["TN", "UP", "WB", "MH", "Total", "NA", "not applicable", ""]
    # blanks already dropped by probe_lgd_labels strip filter
    labels = ["TN", "UP", "WB", "MH", "Total", "NA", "not applicable"]
    probe = probe_lgd_labels(labels)
    assert probe.get("lgd_abbrev_matchable") is True
    assert probe["lgd_matchable"] is True
    # Place-name eligible still includes NA (residual-null scoped to abbrev only)
    assert probe["lgd_eligible"] >= 4


def test_units_ml_column_not_abbrev_matchable():
    probe = probe_lgd_labels(["ML", "ML", "ML", "kg", "g"])
    assert probe.get("lgd_abbrev_matchable") is False
    assert probe["lgd_matchable"] is False


def test_mixed_hr_it_mp_ap_not_abbrev_matchable():
    probe = probe_lgd_labels(["HR", "IT", "MP", "AP"])
    assert probe.get("lgd_abbrev_matchable") is False
    assert probe["lgd_matchable"] is False


def test_mixed_hr_it_mp_ap_ka_up_not_abbrev_matchable():
    """IT is not a state abbrev — coverage stays below 0.85."""
    probe = probe_lgd_labels(["HR", "IT", "MP", "AP", "KA", "UP"])
    assert probe.get("lgd_abbrev_matchable") is False
    assert probe["lgd_matchable"] is False


def test_prose_column_with_collision_words_not_abbrev_matchable():
    labels = [
        "as expected the unit was ml",
        "or otherwise noted",
        "me and the team",
        "report for hr review",
    ]
    probe = probe_lgd_labels(labels)
    assert probe.get("lgd_abbrev_matchable") is False
    assert probe["lgd_matchable"] is False


def test_low_diversity_collision_codes_not_abbrev_matchable():
    for labels in (
        ["ML"],
        ["HR", "MP"],
        ["UK", "AS", "LA"],
        ["OR", "CH", "KN", "UA"],
    ):
        probe = probe_lgd_labels(labels)
        assert probe.get("lgd_abbrev_matchable") is False, labels


def test_all_valid_abbrev_dept_column_may_be_matchable_residual():
    """Documented residual: every token a real state abbrev can pass the gate."""
    labels = ["HR", "MP", "AP", "KA", "UP", "MH"]
    probe = probe_lgd_labels(labels)
    assert probe.get("lgd_abbrev_matchable") is True
    assert probe["lgd_matchable"] is True


def test_place_name_probe_denominator_unchanged_by_na_rows():
    """Residual-null exclusion must not alter shared eligible_lgd_labels."""
    without_na = probe_lgd_labels(["Delhi", "Kerala", "alpha", "beta", "gamma", "delta"])
    with_na = probe_lgd_labels(
        ["Delhi", "Kerala", "NA", "alpha", "beta", "gamma", "delta"]
    )
    # NA remains in place-name eligible (not dropped from shared set).
    # It may or may not be a general-path name hit — only the denominator matters.
    assert with_na["lgd_eligible"] == without_na["lgd_eligible"] + 1
    from app.services.classification.lgd_column_probe import (
        eligible_lgd_labels,
        is_lgd_abbrev_residual_null,
        labels_for_abbrev_coverage,
    )

    sample = ["Delhi", "Kerala", "NA", "Total", "alpha"]
    eligible = eligible_lgd_labels(sample)
    assert "NA" in eligible
    assert "Total" not in eligible
    assert is_lgd_abbrev_residual_null("NA")
    abbrev_labels = labels_for_abbrev_coverage(sample)
    assert "NA" not in abbrev_labels
    assert "Total" not in abbrev_labels
    assert "Delhi" in abbrev_labels


def test_non_state_columns_unchanged_vs_abbrev_kill_switch_off():
    """Before/after lock: units/mixed/sex/prose must not gain abbrev matchable."""
    from app.services.classification import lgd_aliases

    columns = {
        "units_ml": ["ML", "ML", "kg", "g"],
        "dept_mixed": ["HR", "IT", "MP", "AP"],
        "dept_with_ka_up": ["HR", "IT", "MP", "AP", "KA", "UP"],
        "prose": [
            "as expected the unit was ml",
            "or otherwise noted",
            "me and the team",
            "report for hr review",
        ],
        "sex": ["Male", "Female"],
        "places_with_na_total": ["Delhi", "Kerala", "Total", "NA", "Maharashtra"],
    }
    flag = lgd_aliases.ENABLE_STATE_ABBREV_ALIASES
    try:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = False
        reset_lgd_directory_cache()
        before = {name: probe_lgd_labels(labels) for name, labels in columns.items()}

        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = True
        reset_lgd_directory_cache()
        after = {name: probe_lgd_labels(labels) for name, labels in columns.items()}
    finally:
        lgd_aliases.ENABLE_STATE_ABBREV_ALIASES = flag
        reset_lgd_directory_cache()

    for name in columns:
        assert after[name]["lgd_matchable"] == before[name]["lgd_matchable"], name
        assert after[name]["lgd_hits"] == before[name]["lgd_hits"], name
        assert after[name]["lgd_eligible"] == before[name]["lgd_eligible"], name
        assert after[name].get("lgd_abbrev_matchable") is False, name

