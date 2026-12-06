"""Values-based Classify match probe: sample, merge, verify-all, stale rules."""
from __future__ import annotations

import os

import pytest

from app.services.classification.column_match_probe import (
    PathStats,
    merge_standard_paths,
    path_qualifies,
    probe_column_values,
    stratified_sample,
)
from app.services.classification.classifications import (
    _classifications_from_table_data,
    _looks_like_non_classification_column_name,
)


def test_stratified_sample_evenly_spaced_and_deterministic():
    values = [f"label-{i:03d}" for i in range(100)]
    a = stratified_sample(values, sample_size=10)
    b = stratified_sample(list(reversed(values)), sample_size=10)
    assert len(a) == 10
    assert a == b
    # Not the first 10 lexicographic alone when n >> sample — spans the range.
    assert a[0] == "label-000"
    assert a[-1] == "label-099"
    assert a[1] != "label-001" or a[2] != "label-002"


def test_path_qualifies_requires_both_thresholds():
    assert not path_qualifies(PathStats(hits=2, attempted=2, path="domain"), 3, 0.4)
    assert path_qualifies(PathStats(hits=10, attempted=20, path="verify"), 3, 0.4)
    assert not path_qualifies(PathStats(hits=5, attempted=20, path="verify"), 3, 0.4)


def test_merge_keeps_verify_when_domain_fails_min_hits():
    """domain 2/2=100% fails min hits; verify 10/20=50% passes → keep verify."""
    domain = PathStats(hits=2, attempted=2, path="domain")
    verify = PathStats(hits=10, attempted=20, path="verify")
    result = merge_standard_paths("nic_2008", "NIC 2008", domain, verify, min_hits=3, min_rate=0.4)
    assert result.qualifies
    assert result.path == "verify"
    assert result.hits == 10
    assert result.attempted == 20


def test_merge_both_qualify_picks_whole_path_by_rate_then_hits():
    domain = PathStats(hits=8, attempted=10, path="domain")  # 0.8
    verify = PathStats(hits=12, attempted=20, path="verify")  # 0.6
    result = merge_standard_paths("nco_2015", "NCO 2015", domain, verify, min_hits=3, min_rate=0.4)
    assert result.qualifies
    assert result.path == "domain"
    assert result.hits == 8

    # Same rate → higher hits wins (whole path).
    d2 = PathStats(hits=5, attempted=10, path="domain")
    v2 = PathStats(hits=8, attempted=16, path="verify")
    r2 = merge_standard_paths("nco_2015", "NCO 2015", d2, v2, min_hits=3, min_rate=0.4)
    assert r2.qualifies
    assert r2.path == "verify"
    assert r2.hits == 8


def test_merge_neither_does_not_qualify():
    domain = PathStats(hits=1, attempted=10, path="domain")
    verify = PathStats(hits=2, attempted=10, path="verify")
    result = merge_standard_paths("nco_2015", "NCO 2015", domain, verify, min_hits=3, min_rate=0.4)
    assert not result.qualifies


def test_sex_and_toc_still_filtered_as_before():
    assert _looks_like_non_classification_column_name("Contents")
    assert _looks_like_non_classification_column_name("Page No.")
    table = {
        "title": "Population by sex",
        "columns": ["Sex"],
        "rows": [
            {"Sex": "Male"},
            {"Sex": "Female"},
            {"Sex": "Male"},
            {"Sex": "Female"},
        ],
    }
    dims = _classifications_from_table_data([table])
    assert "Sex" in dims


@pytest.mark.skipif(
    not os.path.isfile(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "data",
            "nic_2008_concordance.csv",
        )
    ),
    reason="bundled NIC concordance missing",
)
def test_industry_activity_values_kept_despite_free_text_shape():
    """Long near-unique industry titles must not be dropped by free-text alone."""
    # Real NIC titles — long enough to trip free-text (avg_len>=24, uniqueness high).
    activities = [
        "Growing of wheat",
        "Growing of jowar, bajra and millets",
        "Growing of other cereals",
        "Growing of rice",
        "Growing of vegetables and melons",
        "Growing of sugarcane",
        "Growing of tobacco",
        "Growing of fibre crops",
        "Manufacture of textiles",
        "Retail sale in non-specialized stores",
        "Construction of buildings",
        "Freight transport by road",
    ]
    table = {
        "title": "Establishments by activity",
        "columns": ["Industry"],
        "rows": [{"Industry": a} for a in activities],
    }
    # Force free-text shape: each distinct, long labels, uniqueness ≈ 1.
    dims = _classifications_from_table_data([table])
    assert "Industry" in dims


@pytest.mark.skipif(
    not os.path.isfile(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "data",
            "nco_2015_concordance.csv",
        )
    )
    or not os.path.isfile(
        os.path.join(
            os.path.dirname(__file__),
            "..",
            "data",
            "nic_2008_concordance.csv",
        )
    ),
    reason="bundled concordances missing",
)
def test_strong_domain_still_surfaces_nic_via_verify_all(monkeypatch):
    """Strong occupation domain + NCO hit must not hide NIC when keyword also qualifies."""
    monkeypatch.setenv("DHARA_CLASSIFY_DOMAIN_VERIFY_ALL", "on")
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_MIN_HIT_COUNT", "2")
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_MIN_HIT_RATE", "0.25")
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_SAMPLE_SIZE", "20")
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_CACHE", "off")

    from app.services.classification.column_match_probe import clear_probe_caches
    clear_probe_caches()

    # Mix occupation titles and industry titles so both catalogues can qualify
    # on the verify-all keyword path.
    values = [
        "Elected Official, Union Government",
        "Elected Official, State Government",
        "Elected Official, Local Bodies",
        "Growing of wheat",
        "Growing of rice",
        "Growing of sugarcane",
        "Growing of tobacco",
        "Manufacture of textiles",
    ]
    # Force strong occupation domain so domain probe runs first.
    from app.services.classification import domain_prototypes as dp
    from app.services.classification import column_match_probe as cmp

    monkeypatch.setattr(
        cmp,
        "score_domains",
        lambda sample: dp.DomainScore(
            domain_key="occupation",
            confidence="strong",
            scores={"occupation": 0.9, "industry": 0.2},
            candidate_standard_ids=("nco_2015",),
        ),
    )

    result = probe_column_values(values)
    ids = {c["standard_id"] for c in result["suggest_candidates"]}
    assert "nco_2015" in ids
    assert "nic_2008" in ids or "nic_2025" in ids
    # Multi-qualifier → no silent auto-select.
    if len(result["suggest_candidates"]) > 1:
        assert result["selected_standard_id"] is None
        assert result["auto_selected"] is False


def test_stale_ineligible_selection_clears_suggestion_not_confirmed_codes():
    """Mirror frontend stale rule: drop selection + unconfirmed matches; keep codes."""
    suggest_candidates = [{"standard_id": "nic_2008", "name": "NIC 2008"}]
    allowed = {c["standard_id"] for c in suggest_candidates}
    selected = "nco_2015"
    suggestion_source = "nco_2015"
    unconfirmed_matches = {"Teacher": {"code": "2330.0100"}}
    confirmed_codes = [{"code": "01111", "value": "Growing of wheat", "definition": "ok"}]

    if selected not in allowed:
        selected = None
    if suggestion_source not in allowed:
        suggestion_source = None
        unconfirmed_matches = {}

    assert selected is None
    assert suggestion_source is None
    assert unconfirmed_matches == {}
    assert confirmed_codes[0]["code"] == "01111"


_DEATH_TABLE_OCCUPATIONS = [
    "PROFESSIONAL / TECHNICAL RELATED WORKERS",  # span crosswalk
    "ADMINISTRATIVE, EXECUTIVE AND MANAGERIAL WORKERS",
    "CLERICAL WORKERS",
    "SALE WORKERS",
    "SERVICE WORKERS",
    "FARMERS / FISHERMEN / HUNTERS",
    "PRODUCTION AND OTHER RELATED WORKERS",
    "HOUSEWIFE / NON-WORKERS",  # not_an_occupation — skipped
    "OTHERS",
    "TOTAL",
]


@pytest.mark.skipif(
    not os.path.isfile(
        os.path.join(os.path.dirname(__file__), "..", "data", "nco_2015_concordance.csv")
    )
    or not os.path.isfile(
        os.path.join(os.path.dirname(__file__), "..", "data", "nco_legacy_crosswalk.csv")
    ),
    reason="bundled NCO concordance/crosswalk missing",
)
def test_death_table_nco_probe_unlocks_under_defaults(monkeypatch):
    """CRS major-group labels (incl. span) qualify NCO under default thresholds."""
    monkeypatch.delenv("DHARA_CLASSIFY_PROBE_MIN_HIT_COUNT", raising=False)
    monkeypatch.delenv("DHARA_CLASSIFY_PROBE_MIN_HIT_RATE", raising=False)
    monkeypatch.delenv("DHARA_CLASSIFY_PROBE_FUZZY_THRESHOLD", raising=False)
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_CACHE", "off")

    from app.services.classification.column_match_probe import clear_probe_caches

    clear_probe_caches()
    result = probe_column_values(_DEATH_TABLE_OCCUPATIONS)
    ids = {c["standard_id"] for c in result["suggest_candidates"]}
    assert result["matchable"] is True
    assert "nco_2015" in ids
    nco = next(c for c in result["suggest_candidates"] if c["standard_id"] == "nco_2015")
    assert nco["hits"] >= 3
    assert nco["hit_rate"] >= 0.4


@pytest.mark.skipif(
    not os.path.isfile(
        os.path.join(os.path.dirname(__file__), "..", "data", "nic_2008_concordance.csv")
    ),
    reason="bundled NIC concordance missing",
)
def test_nic_parent_titles_unlock_probe_under_defaults(monkeypatch):
    """Section/division/class titles qualify NIC without requiring leaf-only strings."""
    monkeypatch.delenv("DHARA_CLASSIFY_PROBE_MIN_HIT_COUNT", raising=False)
    monkeypatch.delenv("DHARA_CLASSIFY_PROBE_MIN_HIT_RATE", raising=False)
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_CACHE", "off")

    from app.services.classification.column_match_probe import clear_probe_caches

    clear_probe_caches()
    values = [
        "Agriculture, forestry and fishing",
        "Crop and animal production, hunting and related service activities",
        "Growing of non-perennial crops",
        "Growing of cereals (except rice), leguminous crops and oil seeds",
        "Growing of wheat",
        "Growing of rice",
        "Growing of sugarcane",
        "TOTAL",
    ]
    result = probe_column_values(values)
    ids = {c["standard_id"] for c in result["suggest_candidates"]}
    assert result["matchable"] is True
    assert "nic_2008" in ids or "nic_2025" in ids


@pytest.mark.skipif(
    not os.path.isfile(
        os.path.join(os.path.dirname(__file__), "..", "data", "nco_legacy_crosswalk.csv")
    ),
    reason="bundled NCO crosswalk missing",
)
def test_residuals_alone_do_not_unlock_nco_probe(monkeypatch):
    monkeypatch.setenv("DHARA_CLASSIFY_PROBE_CACHE", "off")
    from app.services.classification.column_match_probe import clear_probe_caches

    clear_probe_caches()
    result = probe_column_values(
        ["HOUSEWIFE / NON-WORKERS", "OTHERS", "TOTAL", "NOT STATED"]
    )
    nco = [c for c in result["suggest_candidates"] if c["standard_id"] == "nco_2015"]
    assert nco == []
