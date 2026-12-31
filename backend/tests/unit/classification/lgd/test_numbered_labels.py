"""Place labels with a list number in front ("1. Andhra Pradesh", "10. Jammu & Kashmir").

A numbered label matches the way the bare name does, and only where the label
as written does not already fill a code. Ported from #186/#187 (Rahul's
numbered state labels) onto the per-state LGD matcher.
"""
from __future__ import annotations

import pytest

from app.services.classification.classifications import (
    _enrich_column_with_probe,
    _is_classify_display_column,
)
from app.services.classification.lgd_column_probe import probe_lgd_labels
from app.services.classification.lgd_directory import strip_list_number
from app.services.classification.lgd_matching import match_lgd_column, match_lgd_values

NUMBERED_STATES = [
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


def _codes(*values):
    return [{"code": "", "value": v, "definition": None} for v in values]


@pytest.mark.parametrize(
    "label, bare",
    [
        ("1. Andhra Pradesh", "Andhra Pradesh"),
        ("10. Jammu & Kashmir", "Jammu & Kashmir"),
        ("1.Kerala", "Kerala"),
        ("12) Karnataka", "Karnataka"),
        ("(3) Goa", "Goa"),
        ("2 - Bihar", "Bihar"),
        ("4: North West", "North West"),
    ],
)
def test_strip_list_number(label, bare):
    assert strip_list_number(label) == bare


@pytest.mark.parametrize(
    "label",
    ["Andhra Pradesh", "10", "1.5 lakh", "2011-12", "4-A Block", "12.A", "1. ", "Ward No. 2"],
)
def test_strip_list_number_leaves_other_labels(label):
    assert strip_list_number(label) is None


def test_numbered_state_column_is_lgd_matchable():
    probe = probe_lgd_labels(["All India", *NUMBERED_STATES])
    assert probe["lgd_matchable"] is True
    assert probe["lgd_hits"] == len(NUMBERED_STATES)
    column = _enrich_column_with_probe({"name": "Territory", "codes": _codes("All India", *NUMBERED_STATES)})
    assert column["lgd_matchable"] is True
    assert _is_classify_display_column(column) is True


def test_numeric_only_column_remains_ineligible():
    probe = probe_lgd_labels(["1", "2", "10"])
    assert probe["lgd_hits"] == 0
    assert probe["lgd_matchable"] is False
    column = _enrich_column_with_probe({"name": "Serial", "codes": _codes("1", "2", "10")})
    assert column["lgd_matchable"] is False
    assert _is_classify_display_column(column) is False


@pytest.mark.parametrize(
    "label, code",
    [
        ("10. Jammu & Kashmir", "1"),
        ("1. Andhra Pradesh", "28"),
        ("9. Himachal Pradesh", "2"),
        ("(3) Goa", "30"),
    ],
)
def test_numbered_state_labels_autofill_official_codes(label, code):
    m = match_lgd_values([label])[label]
    assert m["entity_type"] == "state"
    assert str(m["lgd_code"]) == code
    assert m["auto_fill"] is True
    assert not m["ambiguous"]
    assert m["matched_as"] == strip_list_number(label)


def test_numbered_state_column_fills_every_state():
    result = match_lgd_column(["All India", *NUMBERED_STATES])
    matches = result["matches"]
    assert "All India" not in matches
    for label in NUMBERED_STATES:
        assert matches[label]["entity_type"] == "state", label
        assert matches[label]["auto_fill"] is True, label
    assert matches["10. Jammu & Kashmir"]["lgd_code"] == "1"


def test_all_india_stays_unmatched():
    assert "All India" not in match_lgd_values(["All India", "1. All India"])


def test_numbered_label_matches_like_its_bare_name():
    """Never worse than the bare name: same code and kind when the bare name is clearer."""
    for label in ["2 - Bihar", "3. North West", "5. Chhatisgarh"]:
        bare = strip_list_number(label)
        numbered, plain = match_lgd_values([label])[label], match_lgd_values([bare])[bare]
        assert (numbered["lgd_code"], numbered["kind"]) == (plain["lgd_code"], plain["kind"]), label


def test_labels_without_a_number_are_unchanged():
    """The fallback only runs for labels with a list number."""
    for label in ["Andhra Pradesh", "Jammu & Kashmir", "North West", "Bihar"]:
        assert "matched_as" not in match_lgd_values([label])[label], label
