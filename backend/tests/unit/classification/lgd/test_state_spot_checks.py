"""Each bundled state's codes resolve, within that state and across all of them."""
from __future__ import annotations

import time

import pytest

from app.services.classification.lgd_matching import (
    detailed_states,
    get_lgd_directory,
    match_lgd_column,
    match_lgd_values,
)

# state code -> (district name, its LGD code, two other districts in the state)
SPOTS = {
    "6": ("Gurugram", "62", ("Panipat", "Karnal")),
    "7": ("New Delhi", "79", ("Central", "South")),
    "9": ("Lucknow", "162", ("Agra", "Varanasi")),
    "19": ("Kolkata", "315", ("Howrah", "Nadia")),
    "29": ("Bengaluru Urban", "525", ("Kodagu", "Mandya")),
    "30": ("North Goa", "551", ("South Goa", "Kushavati")),
}


def test_every_bundled_state_has_a_spot_check():
    assert {s["code"] for s in detailed_states()} == set(SPOTS)


@pytest.mark.parametrize("state", sorted(SPOTS, key=int))
def test_district_resolves_by_name_and_code_within_its_state(state):
    name, code, others = SPOTS[state]
    within = match_lgd_values([name, code], states=frozenset({state}))
    by_name = within[name]
    assert (by_name["entity_type"], by_name["lgd_code"]) == ("district", code)
    assert by_name["state_code"] == state
    assert any(c["lgd_code"] == code for c in within[code]["candidates"])
    # A column of the state's districts finds the state and fills both.
    column = match_lgd_column([name, *others, name.upper(), others[0].lower()])
    assert column["scope"]["states"] == [state], column["scope"]
    assert column["matches"][name]["lgd_code"] == code
    assert all(m["auto_fill"] for m in column["matches"].values()), column["matches"]


def test_kolkata_district_is_kept_though_it_has_no_villages():
    directory = get_lgd_directory()
    kolkata = [r for r in directory.by_code("315") if r["entity_type"] == "district"]
    assert kolkata and kolkata[0]["name_english"] == "Kolkata"


def test_bare_ward_numbers_are_named_with_their_body():
    hits = get_lgd_directory().search("Ward No. 1", states=frozenset({"9"}))
    # Not 143 identical "Ward No. 1"s: each carries its body's name.
    assert all(" - " in m["name_english"] for m in hits["matches"])


@pytest.mark.slow
def test_speed_budgets_with_every_state_loaded():
    from app.services.classification.lgd_directory import Directory, lgd_state_files
    from app.services.classification.lgd_state_files import merge_state_files

    # Relative to reading the files, so a busy machine does not fail it: about
    # 5x today; the old quadratic indexing was far beyond 15x.
    started = time.monotonic()
    merge_state_files(lgd_state_files())
    read = time.monotonic() - started
    started = time.monotonic()
    directory = Directory.load()
    assert time.monotonic() - started < 15 * read + 5
    for miss in ("zzqx", "Grand Totals", "Ghaziabadd", "Not a place at all"):
        started = time.monotonic()
        directory.search(miss)
        assert time.monotonic() - started < 0.25, miss
    values = [n for n, _c, _o in SPOTS.values()] * 10 + ["Ward No. 7", "Rampur", "Total"]
    get_lgd_directory()  # the shared directory, built outside the timing
    started = time.monotonic()
    match_lgd_column(values)
    assert time.monotonic() - started < 5


def test_former_district_names_reach_the_current_ones():
    column = match_lgd_column(["Bangalore", "Mysore", "Belgaum", "Gulbarga"])
    names = {v: m["name_english"] for v, m in column["matches"].items()}
    assert names == {
        "Bangalore": "Bengaluru Urban", "Mysore": "Mysuru",
        "Belgaum": "Belagavi", "Gulbarga": "Kalaburagi",
    }
    assert all(m["auto_fill"] and m["entity_type"] == "district" for m in column["matches"].values())
    mixed = match_lgd_column(["Gurgaon", "Mewat", "Allahabad", "Calcutta", "Burdwan"])["matches"]
    assert mixed["Allahabad"]["name_english"] == "Prayagraj"  # not a Haryana village
    assert mixed["Burdwan"]["ambiguous"]  # split into Purba and Paschim Bardhaman
