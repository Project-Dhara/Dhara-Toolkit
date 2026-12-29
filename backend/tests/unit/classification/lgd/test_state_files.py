"""Per-state LGD files: CSV build, validation, loading, data version."""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path

import pytest

from app.services.classification import lgd_state_files as sf
from app.services.classification.lgd_state_files import (
    LgdBuildError,
    build_state_file,
    downloaded_date_from_name,
    load_state_files,
    parse_village_csv,
    state_file_name,
    state_file_paths,
    validate_state_data,
)

HEADER = (
    "State Code,State Name(In English),District Code,District Name (In English),"
    "Sub-District Code,Sub-District Name (In English),Village Code,"
    "Village Name (In English),Village Name (In Local),Village Category,"
    "Village Status,Census 2011 Code"
)
ROWS = [
    "30,Goa,793,Kushavati,5619,Canacona,627023,Agonda,,Rural,Inhabitant,627023",
    "30,Goa,793,Kushavati,5619,Canacona,924816,Chaudi,Chaudi,Unmapped,Inhabitant,0",
    "30,Goa,551,North Goa,5608,Bardez,626692,Moira (Ct),,Urban,Inhabitant,626692",
]


def _csv(*rows: str, header: str = HEADER) -> bytes:
    return ("\n".join([header, *rows]) + "\n").encode("utf-8")


# -- bundled data ----------------------------------------------------------

def test_every_bundled_state_file_is_valid_and_loads():
    paths = state_file_paths()
    assert {p.name for p in paths} >= {"07_delhi.json.gz", "30_goa.json.gz"}
    for path in paths:
        data = sf.read_state_file(path)
        assert validate_state_data(data) == [], path.name
        state = data["revenue"][0]
        assert path.name == state_file_name(state["state_lgd_code"], state["state_name_english"])
    assert len(load_state_files()) == len(paths)


def test_bundled_goa_file_records_the_exports_it_was_built_from():
    """Exports are read once and not kept; the state file lists each one it used."""
    goa = sf.read_state_file(sf.lgd_data_dir() / "states" / "30_goa.json.gz")
    kinds = sorted(s["kind"] for s in goa["sources"])
    assert kinds == sorted([
        "villages", "villages", "districts", "sub_districts",
        "urban_local_bodies", "urban_wards", "village_panchayats",
    ])
    for source in goa["sources"]:
        assert re.fullmatch(r"[0-9a-f]{64}", source["sha256"]), source
        assert source["rows"] > 0 and source["downloaded"], source
    assert not (sf.lgd_data_dir() / "sources").exists()


def test_state_file_round_trips_and_is_reproducible(tmp_path):
    data = {"revenue": [{"state_name_english": "Gōa"}], "n": [1, 2]}
    a, b = tmp_path / "a.json.gz", tmp_path / "b.json.gz"
    sf.write_state_file(a, data)
    sf.write_state_file(b, data)
    assert sf.read_state_file(a) == data
    assert a.read_bytes() == b.read_bytes()  # no timestamp in the gzip header


# -- CSV parsing -----------------------------------------------------------

def test_parse_normalises_header_spacing_and_nulls_census_placeholders():
    rows = parse_village_csv(_csv(*ROWS))
    assert [r["village_code"] for r in rows] == ["627023", "924816", "626692"]
    assert rows[0]["census_2011_code"] == "627023"
    assert rows[1]["census_2011_code"] is None  # "0" is a placeholder, not a code
    assert rows[1]["village_name_local"] == "Chaudi"


def test_parse_skips_title_lines_and_reads_bom():
    raw = b"\xef\xbb\xbf" + b"Village Details of Goa\n\n" + _csv(*ROWS)
    assert len(parse_village_csv(raw)) == 3


def test_parse_accepts_alternative_header_spellings():
    header = (
        "State LGD Code,State Name,District LGD Code,District Name,Sub District LGD Code,"
        "Sub District Name,Village LGD Code,Village Name"
    )
    rows = parse_village_csv(_csv("30,Goa,793,Kushavati,5619,Canacona,627023,Agonda", header=header))
    assert rows[0]["village_name"] == "Agonda"


@pytest.mark.parametrize(
    "raw, message",
    [
        (b"a,b,c\n1,2,3\n", "no header row"),
        (_csv(header=HEADER.replace("District Code,", "")), "missing required column"),
        (_csv("30,Goa,793,Kushavati,5619,Canacona,6.27023E+05,Agonda,,,,"), "converted to a number"),
        (_csv("30,Goa,793,Kushavati,5619,Canacona,627023.0,Agonda,,,,"), "converted to a number"),
        (_csv("30,Goa,793,Kushavati,5619,Canacona,62A,Agonda,,,,"), "not a whole number"),
        (_csv("30,Goa,793,Kushavati,5619,Canacona,0,Agonda,,,,"), "blank or zero"),
        (_csv("30,Goa,793,Kushavati,5619,Canacona,627023,,,,,"), "village_name is blank"),
        (_csv(), "no data rows"),
        ("Village Code\n1\n".encode("utf-16"), "not UTF-8"),
    ],
)
def test_parse_rejects_bad_exports_with_a_clear_message(raw, message):
    with pytest.raises(LgdBuildError, match=message):
        parse_village_csv(raw)


# -- building --------------------------------------------------------------

def test_build_makes_the_delhi_shaped_tree():
    data = build_state_file(parse_village_csv(_csv(*ROWS)), source="goa.csv", downloaded="2026-12-08")
    assert data["schema"] == sf.STATE_FILE_SCHEMA
    assert data["validation"]["counts"] == {"state": 1, "district": 2, "sub_district": 2, "village": 3}
    state = data["revenue"][0]
    assert [d["district_name_english"] for d in state["districts"]] == ["North Goa", "Kushavati"]
    village = state["districts"][1]["sub_districts"][0]["villages"][0]
    assert village["village_lgd_code"] == "627023"
    assert village["hierarchy"] == "Canacona(Sub-District) / Kushavati(District) / Goa(State)"
    assert village["hierarchy_parts"] == {
        "sub_district": "Canacona", "district": "Kushavati", "state": "Goa",
    }
    assert validate_state_data(data) == []


@pytest.mark.parametrize(
    "rows, message",
    [
        (ROWS + ["27,Maharashtra,1,Pune,2,Haveli,3,Wagholi,,,,"], "more than one state"),
        (ROWS + [ROWS[0]], "appears twice"),
        (ROWS + ["30,Goa,793,Kushavti,5619,Canacona,627099,X,,,,"], "several names"),
        (ROWS + ["30,Goa,551,North Goa,5619,Canacona,627099,X,,,,"], "under districts"),
    ],
)
def test_build_rejects_inconsistent_exports(rows, message):
    with pytest.raises(LgdBuildError, match=message):
        build_state_file(parse_village_csv(_csv(*rows)), source="x.csv")


def test_build_reports_repeated_village_names():
    rows = ROWS + ["30,Goa,551,North Goa,5608,Bardez,626699,Agonda,,,,"]
    data = build_state_file(parse_village_csv(_csv(*rows)), source="x.csv")
    assert any("agonda" in issue for issue in data["validation"]["issues"])


def test_downloaded_date_and_file_name_helpers():
    assert downloaded_date_from_name("LGD_Goa_villages_08Dec2026.csv") == "2026-12-08"
    assert downloaded_date_from_name("goa.csv") is None
    assert state_file_name("7", "Delhi") == "07_delhi.json.gz"
    assert state_file_name("35", "Andaman And Nicobar Islands") == "35_andaman_and_nicobar_islands.json.gz"


# -- validation and loading -----------------------------------------------

def test_validation_flags_hand_made_json_with_other_key_names():
    data = {"revenue": [{"entity_type": "state", "code": "30", "name": "Goa", "districts": [
        {"entity_type": "district", "districtCode": "551", "label": "North Goa"},
    ]}]}
    problems = validate_state_data(data)
    assert any("state_lgd_code" in p for p in problems)
    assert any("district_lgd_code" in p for p in problems)
    assert validate_state_data([]) == ["file is not a JSON object"]
    assert "exactly one state" in validate_state_data({"revenue": []})[0]


def _write(path: Path, data) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


def test_loader_skips_invalid_and_duplicate_files_and_logs(tmp_path, caplog):
    good = build_state_file(parse_village_csv(_csv(*ROWS)), source="goa.csv")
    paths = [
        _write(tmp_path / "30_goa.json", good),
        _write(tmp_path / "30_goa_copy.json", good),
        _write(tmp_path / "99_bad.json", {"revenue": [{"entity_type": "state", "name": "X"}]}),
    ]
    (tmp_path / "98_broken.json").write_text("{not json", encoding="utf-8")
    paths.append(tmp_path / "98_broken.json")
    with caplog.at_level(logging.ERROR):
        loaded = load_state_files(paths)
    assert [p.name for p, _ in loaded] == ["30_goa.json"]
    text = caplog.text
    assert "30_goa_copy.json skipped: state 30 already loaded" in text
    assert "99_bad.json skipped" in text and "state_lgd_code" in text
    assert "98_broken.json skipped: cannot read JSON" in text


def test_data_version_changes_with_content(tmp_path):
    path = _write(tmp_path / "30_goa.json", {"a": 1})
    before = sf.lgd_data_version([path])
    assert sf.lgd_data_version([path]) == before
    _write(path, {"a": 2})
    assert sf.lgd_data_version([path]) != before
