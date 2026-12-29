"""LGD portal Excel exports: reading, classifying, and adding them to a state file."""
from __future__ import annotations

from xml.sax.saxutils import escape

import pytest

from app.services.classification.lgd_exports import (
    build_state_from_exports,
    read_export,
    read_xml_spreadsheet,
)
from app.services.classification.lgd_state_files import LgdBuildError, validate_state_data

FOOTER = "Dec 29, 2026, 1:36 PM"


def _sheet(*rows: list[str]) -> bytes:
    """An Excel 2003 XML Spreadsheet like the LGD portal's .xls downloads."""
    body = "".join(
        "<Row>" + "".join(
            f'<Cell><Data ss:Type="String">{escape(c)}</Data></Cell>' if c else "<Cell/>"
            for c in row
        ) + "</Row>"
        for row in rows
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?><?mso-application progid="Excel.Sheet"?>'
        '<Workbook xmlns="urn:schemas-microsoft-com:office:spreadsheet" '
        'xmlns:ss="urn:schemas-microsoft-com:office:spreadsheet">'
        f'<Worksheet ss:Name="Sheet1"><Table>{body}</Table></Worksheet></Workbook>'
    ).encode("utf-8")


def _export(title: str, header: list[str], sub: list[str] | None, rows: list[list[str]], name="x.xls"):
    lines = [["Local Government Directory"], [title], []]
    lines.append(header)
    if sub:
        lines.append(sub)
    lines.extend(rows)
    lines.extend([[""] * len(header), [FOOTER]])
    return read_export(name, _sheet(*lines))


VILLAGE_HEADER = [
    "S.No.", "District Code", "District Name", "Sub-District Code", "Sub-District Name",
    "Village Code", "Village Version", "Village Name", "Village Name", "Village Status",
    "Census 2001 Code", "Census 2011 Code", "Remark",
]
VILLAGE_SUB = ["", "", "(In English)", "", "(In English)", "", "", "(In English)", "(In Local)"]
VILLAGE_ROWS = [
    ["1", "793", "Kushavati", "5619", "Canacona", "627023", "1", "Agonda", "", "Inhabitant", "00035300", "627023", ""],
    ["2", "551", "North Goa", "5608", "Bardez", "626692", "1", "Moira (Ct)", "", "Inhabitant", "00001200", "626692", ""],
    ["3", "552", "South Goa", "5616", "Salcete", "626923", "1", "Margao", "", "Inhabitant", "", "0", ""],
]


def villages(rows=VILLAGE_ROWS, title="All Villages of Goa(State code : 30) State"):
    return _export(title, VILLAGE_HEADER, VILLAGE_SUB, rows, "villageofSpecificState.xls")


def districts():
    return _export(
        "All Districts of Goa(State Code:30) State",
        ["S. No.", "District Code", "District Version", "District Name", "District Name",
         "Census 2001 Code", "Census 2011 Code"],
        ["", "", "", "(In English)", "(In Local)"],
        [["1.0", "793", "1", "Kushavati", "", "", ""],
         ["2.0", "551", "1", "North Goa", "NORTH GOA", "01", "585"],
         ["3.0", "552", "2", "South Goa", "SOUTH GOA", "02", "586"]],
    )


ULB_HEADER = [
    "S.No.", "Localbody Type Code", "Localbody Type Name", "Localbody Code", "Localbody Version",
    "Local Body Name", "Local Body Name", "Census 2001 Code", "Census 2011 Code",
]


def ulbs(c01="803249", c11="5"):
    return _export(
        "Urban Local bodies of Goa(State Code:30) State",
        ULB_HEADER,
        ["", "", "", "", "", "(In English)", "(In Local)"],
        [["1.0", "5", "Municipality", "252087", "3", "Margao", "Margao", c01, c11]],
    )


def wards(body="252087"):
    return _export(
        "Urban local bodies and wards of Goa(State code:30) State",
        ["S.No.", "Local Body Code", "Local Body Name", "Ward Code", "Ward Number", "Ward Name"],
        None,
        [["1", body, "Margao", "1001", "1", "Margao (M Cl) - Ward No.1"],
         ["2", body, "Margao", "1002", "2", "Margao (M Cl) - Ward No.2"]],
    )


def panchayat_map():
    return _export(
        "Village To Gram Panchayat Mapping Of Goa(State Code : 30) State",
        ["S.No.", "District Code", "District Name", "Subdistrict Code", "Subdistrict Name",
         "Village Code", "Village Name", "Local Body Code", "Local Body Name"],
        ["", "", "(In English)", "", "(In English)", "", "(In English)", "", "(In English)"],
        [["1", "793", "Kushavati", "5619", "Canacona", "627023", "Agonda", "254348", "Agonda"],
         ["2", "551", "North Goa", "5608", "Bardez", "626692", "Moira (Ct)", "254400", "Moira"],
         ["3", "551", "North Goa", "5608", "Bardez", "626692", "Moira (Ct)", "254401", "Moira East"],
         ["4", "552", "South Goa", "5616", "Salcete", "626923", "Margao", "", ""]],
    )


def _villages_of(data):
    return {
        v["village_lgd_code"]: v
        for d in data["revenue"][0]["districts"] for s in d["sub_districts"] for v in s["villages"]
    }


# -- reading ----------------------------------------------------------------

def test_reads_title_two_row_header_rows_and_export_date():
    export = villages()
    assert export.kind == "villages"
    assert export.state == ("30", "Goa")
    assert export.downloaded == "2026-12-29"
    assert export.header[7] == "Village Name (In English)"
    assert export.header[8] == "Village Name (In Local)"
    assert len(export.rows) == 3  # title, sub-header, blank and footer lines dropped


@pytest.mark.parametrize(
    "title, header, kind",
    [
        ("All Blocks of Goa(State Code:30) State", ["S.No.", "Block Code", "Block Name"], "blocks"),
        ("PRI Local bodies of Goa(State Code:30) State", ["S.No.", "Localbody Code", "x"], "panchayats"),
        ("PRI Local Bodies and Wards of Goa(State code:30) State", ["S.No.", "Ward Code", "x"], "panchayat_wards"),
        ("Urban local bodies and wards of Goa state",
         ["S.No.", "Local Body Code", "Ward Code", "District Code"], "urban_wards_coverage"),
        ("Traditional Local bodies of Goa state", ["S.No.", "Local Body Code", "x"], "traditional_local_bodies"),
    ],
)
def test_exports_the_build_does_not_use_are_classified_and_reported(title, header, kind):
    export = _export(title, header, None, [])
    assert export.kind == kind
    assert not export.used
    _data, notes = build_state_from_exports([villages(), export])
    assert any(kind.replace("_", " ") in n and "not used" in n for n in notes)


def test_rejects_files_that_are_not_spreadsheet_exports():
    with pytest.raises(LgdBuildError, match="not a readable"):
        read_xml_spreadsheet(b"not xml at all", "x.xls")
    with pytest.raises(LgdBuildError, match="not an Excel spreadsheet"):
        read_xml_spreadsheet(b"<html></html>", "x.xls")


# -- building ---------------------------------------------------------------

def test_excel_village_export_alone_builds_a_state_file():
    data, _ = build_state_from_exports([villages()])
    assert data["state_lgd_code"] == "30" and data["downloaded"] == "2026-12-29"
    agonda = _villages_of(data)["627023"]
    assert agonda["census_2001_code"] == "00035300"
    assert _villages_of(data)["626923"]["census_2011_code"] is None  # "0" placeholder
    assert validate_state_data(data) == []


def test_csv_and_excel_village_exports_must_agree():
    csv_export = read_export("LGD_Goa_villages_08Dec2026.csv", (
        "State Code,State Name(In English),District Code,District Name (In English),"
        "Sub-District Code,Sub-District Name (In English),Village Code,Village Name (In English),"
        "Village Category\n"
        "30,Goa,793,Kushavati,5619,Canacona,627023,Agonda,Rural\n"
        "30,Goa,551,North Goa,5608,Bardez,626692,Moira (Ct),Urban\n"
        "30,Goa,552,South Goa,5616,Salcete,626923,Margao,Urban\n"
    ).encode())
    data, _ = build_state_from_exports([csv_export, villages()])
    agonda = _villages_of(data)["627023"]
    assert agonda["village_category"] == "Rural"  # from the CSV
    assert agonda["census_2001_code"] == "00035300"  # from the Excel export
    renamed = [r[:7] + ["Agonda Beach"] + r[8:] if r[5] == "627023" else r for r in VILLAGE_ROWS]
    with pytest.raises(LgdBuildError, match="village 627023: village_name"):
        build_state_from_exports([csv_export, villages(renamed)])


def test_district_codes_and_local_names_are_added_and_names_checked():
    data, _ = build_state_from_exports([villages(), districts()])
    by_code = {d["district_lgd_code"]: d for d in data["revenue"][0]["districts"]}
    assert by_code["551"]["census_2011_code"] == "585"
    assert by_code["551"]["district_name_local"] == "NORTH GOA"
    assert by_code["793"]["census_2011_code"] is None
    other = districts()
    other.rows[1][3] = "Uttar Goa"
    with pytest.raises(LgdBuildError, match="district 551 is named 'Uttar Goa'"):
        build_state_from_exports([villages(), other])


def sub_districts(extra=()):
    return _export(
        "All Sub-Districts of Goa(State Code:30) State",
        ["S.No.", "District Code", "District Name", "Sub-District Code", "Sub-District Version",
         "Sub-District Name", "Sub-District Name", "Census 2001 Code", "Census 2011 Code"],
        ["", "", "", "", "", "(In English)", "(In Local)"],
        [["1", "793", "Kushavati", "5619", "1", "Canacona", "", "", "05619"],
         ["2", "551", "North Goa", "5608", "1", "Bardez", "", "", "05608"],
         ["3", "552", "South Goa", "5616", "1", "Salcete", "", "", "05616"],
         *extra],
    )


def test_districts_and_sub_districts_without_villages_are_kept():
    # A wholly urban district (Kolkata in West Bengal) has no villages.
    dist = districts()
    dist.rows.insert(3, ["4.0", "999", "1", "Panaji City", "", "", "900"])
    subs = sub_districts(extra=[["4", "999", "Panaji City", "9999", "1", "Panaji", "", "", ""]])
    data, notes = build_state_from_exports([villages(), dist, subs])
    by_code = {d["district_lgd_code"]: d for d in data["revenue"][0]["districts"]}
    city = by_code["999"]
    assert city["district_name_english"] == "Panaji City"
    assert city["census_2011_code"] == "900"
    assert [s["sub_district_lgd_code"] for s in city["sub_districts"]] == ["9999"]
    assert city["sub_districts"][0]["hierarchy"] == "Panaji City(District) / Goa(State)"
    assert city["sub_districts"][0]["villages"] == []
    assert data["validation"]["counts"]["district"] == 4
    assert data["validation"]["counts"]["sub_district"] == 4
    assert any("district 999 'Panaji City' has no villages; kept" in n for n in notes)


def test_urban_local_bodies_and_wards_become_entities():
    data, notes = build_state_from_exports([villages(), ulbs(c11="803249"), wards()])
    bodies = data["local_governments"]["urban"]["municipalities_and_corporations"]
    assert len(bodies) == 1
    margao = bodies[0]
    assert margao["local_body_lgd_code"] == "252087"
    assert margao["local_body_type"] == "Municipality"
    assert margao["census_2011_code"] == "803249"
    assert margao["hierarchy"] == "Municipality / Goa(State)"
    assert [w["ward_code"] for w in margao["wards"]] == ["1001", "1002"]
    assert margao["wards"][0]["hierarchy"] == "Margao(Municipality) / Goa(State)"
    assert "ward_number" not in margao["wards"][0]  # bare numbers must not become names
    assert data["validation"]["counts"]["ward"] == 2
    assert not any("shifted" in n for n in notes)


def test_wards_listed_by_number_only_are_named_with_their_body():
    bare = wards()
    bare.rows[0][5] = "Ward No. 1"
    bare.rows[1][5] = "ward"
    data, notes = build_state_from_exports([villages(), ulbs(), bare])
    first, second = data["local_governments"]["urban"]["municipalities_and_corporations"][0]["wards"]
    assert first["ward_name_english"] == "Margao - Ward No. 1"
    assert first["listed_as"] == "Ward No. 1"
    assert second["ward_name_english"] == "Margao - ward"
    assert any("2 ward(s) are listed by number only" in n for n in notes)
    named = build_state_from_exports([villages(), ulbs(), wards()])[0]
    assert "listed_as" not in named["local_governments"]["urban"]["municipalities_and_corporations"][0]["wards"][0]


def test_shifted_urban_census_columns_are_kept_without_a_year():
    data, notes = build_state_from_exports([villages(), ulbs(c01="803249", c11="5")])
    margao = data["local_governments"]["urban"]["municipalities_and_corporations"][0]
    assert margao["census_code"] == "803249"
    assert "census_2011_code" not in margao and "census_2001_code" not in margao
    assert any("shifted" in n for n in notes)


def test_wards_need_their_local_body():
    with pytest.raises(LgdBuildError, match="unknown local body 999"):
        build_state_from_exports([villages(), ulbs(), wards(body="999")])
    with pytest.raises(LgdBuildError, match="without the urban local bodies"):
        build_state_from_exports([villages(), wards()])


def test_gram_panchayats_are_kept_on_villages_as_data():
    data, notes = build_state_from_exports([villages(), panchayat_map()])
    vs = _villages_of(data)
    assert vs["627023"]["gram_panchayats"] == [{"lgd_code": "254348", "name_english": "Agonda"}]
    assert [g["lgd_code"] for g in vs["626692"]["gram_panchayats"]] == ["254400", "254401"]
    assert "gram_panchayats" not in vs["626923"]
    assert any("1 village(s) have no gram panchayat" in n for n in notes)


def test_exports_for_another_state_are_rejected():
    with pytest.raises(LgdBuildError, match="different states"):
        build_state_from_exports(
            [villages(), villages(title="All Villages of Kerala(State code : 32) State")]
        )


def test_a_village_export_is_required():
    with pytest.raises(LgdBuildError, match="no village export"):
        build_state_from_exports([districts()])
