"""Excel/CSV DataFrame build must not use PDF header absorption on body rows."""
from __future__ import annotations

import io

import openpyxl

from app.services.ingestion import csv as ingest_csv
from app.services.ingestion import excel as ingest_excel
from app.services.ingestion.utils.dataframe_build import dataframe_from_spreadsheet_rows
from app.services.extraction.pdf.utils.header_utils import dataframe_from_extracted_rows


def test_text_heavy_body_rows_kept_as_data():
    rows = [
        ["Name", "Type", "Status", "Region"],
        ["North Zone Office", "Primary", "Active", "North"],
        ["South Zone Office", "Secondary", "Pending", "South"],
        ["East Zone Office", "Primary", "Active", "East"],
    ]
    df = dataframe_from_spreadsheet_rows(rows)
    assert len(df) == 3
    assert list(df.columns) == ["Name", "Type", "Status", "Region"]
    assert list(df.iloc[0]) == ["North Zone Office", "Primary", "Active", "North"]


def test_short_code_body_rows_not_swallowed_as_headers():
    rows = [
        ["District", "Code", "Category"],
        ["NZ", "A1", "Admin"],
        ["SZ", "B2", "Admin"],
        ["EZ", "C3", "Ops"],
    ]
    df = dataframe_from_spreadsheet_rows(rows)
    assert len(df) == 3
    assert df.iloc[0, 0] == "NZ"
    assert df.iloc[2, 0] == "EZ"


def test_merge_filled_multilevel_headers_preserved():
    rows = [
        ["State", "URBAN", "URBAN", "RURAL", "RURAL"],
        ["State", "Male", "Female", "Male", "Female"],
        ["01", 10, 20, 30, 40],
        ["02", 11, 21, 31, 41],
    ]
    df = dataframe_from_spreadsheet_rows(rows)
    assert len(df) == 2
    meta = df.attrs.get("dhara_column_meta") or []
    paths = [tuple(m.get("header_path") or []) for m in meta]
    assert paths[0] == ("State",)
    assert paths[1] == ("URBAN", "Male")
    assert paths[2] == ("URBAN", "Female")
    assert paths[3] == ("RURAL", "Male")
    assert paths[4] == ("RURAL", "Female")


def test_spreadsheet_keeps_rows_pdf_flattener_can_mis_label():
    """Regression: catalogue-style prose inventory must keep all body rows."""
    rows = [
        ["Table Name", "Variables (Summary)", "Unit", "Remarks"],
        [
            "Scheme Summary Basic Statistics",
            "Scheme name, beneficiaries, budget allocated",
            "Scheme",
            "Annual rollup for districts",
        ],
        [
            "KPI Monitoring Dashboard Metrics",
            "Applications, approvals, pending backlog counts",
            "District",
            "Monthly operational snapshot",
        ],
        [
            "Beneficiary Coverage Report Detail",
            "Households covered, villages reached, outliers",
            "Block",
            "Quarterly field verification",
        ],
    ]
    ss = dataframe_from_spreadsheet_rows(rows)
    assert len(ss) == 3
    # First body cell stays in the body, not promoted into the column name.
    assert "Scheme Summary" in str(ss.iloc[0, 0])


def test_csv_ingest_keeps_leading_body_rows():
    raw = (
        "Name,Type,Status,Region\n"
        "North Zone Office,Primary,Active,North\n"
        "South Zone Office,Secondary,Pending,South\n"
        "East Zone Office,Primary,Active,East\n"
    ).encode("utf-8")
    pre = ingest_csv.ingest_bytes(raw, "zones.csv")
    df = pre["pages_grouped"][1][0]["df"]
    assert len(df) == 3
    assert df.iloc[0, 0] == "North Zone Office"


def test_csv_ingest_healthy_numeric_keeps_layout_shape():
    """Numeric measure CSVs must keep the layout path (gate idle)."""
    raw = (
        "Year,Population,Birth Rate\n"
        "2020,1000,15.2\n"
        "2021,1020,14.8\n"
        "2022,1040,14.5\n"
    ).encode("utf-8")
    pre = ingest_csv.ingest_bytes(raw, "vital.csv")
    df = pre["pages_grouped"][1][0]["df"]
    assert len(df) == 3
    assert list(df.columns)[:3] == ["Year", "Population", "Birth Rate"]
    assert not any(" | " in str(c) for c in df.columns)
    assert not ingest_csv._layout_csv_looks_misparsed(pre, raw)


def test_csv_ingest_flat_eval_gold_falls_back_to_legacy():
    """Layout can swallow early body rows into piped headers; gate → legacy."""
    # Early expected_code values keep leading zeros (text); later bare codes
    # become numeric and trip layout's late data_start — same failure mode as
    # nic_positives / NIC_Merged_All.
    lines = [
        "value,standard,expected_code,expected_level,outcome_required,subset",
        "Growing of tea,nic_2025,012701,subclass,code,clean",
        "Tea plantation and cultivation,nic_2025,012701,subclass,code,paraphrase",
        "tea cultivation,nic_2025,012701,subclass,code,abbrev",
        "Growing of gram,nic_2025,011104,subclass,code,clean",
        "Chickpea farming,nic_2025,011104,subclass,code,paraphrase",
        "gram cultivation,nic_2025,011104,subclass,code,abbrev",
        "Rearing of poultry for egg production,nic_2025,014601,subclass,code,clean",
        "Poultry farming for eggs,nic_2025,014601,subclass,code,paraphrase",
        "poultry egg farming,nic_2025,014601,subclass,code,abbrev",
        "Fishing on a commercial basis in estuaries,nic_2025,031102,subclass,code,clean",
        "Commercial estuary fishing,nic_2025,031102,subclass,code,paraphrase",
        "estuary fishing,nic_2025,031102,subclass,code,abbrev",
        "Gathering of wild honey,nic_2025,023003,subclass,code,clean",
        "Wild honey collection,nic_2025,023003,subclass,code,paraphrase",
        "honey gathering,nic_2025,023003,subclass,code,abbrev",
        "Opencast mining of hard coal,nic_2025,051001,subclass,code,clean",
        "Open cast coal mining,nic_2025,051001,subclass,code,paraphrase",
        "coal mining opencast,nic_2025,051001,subclass,code,abbrev",
        "Mining of aluminium ore (bauxite),nic_2025,072902,subclass,code,clean",
        "Bauxite mining,nic_2025,072902,subclass,code,paraphrase",
        "bauxite extraction,nic_2025,072902,subclass,code,abbrev",
        "Mining of dolomite,nic_2025,081004,subclass,code,clean",
        "Dolomite quarrying,nic_2025,081004,subclass,code,paraphrase",
        "dolomite mining,nic_2025,081004,subclass,code,abbrev",
        "Rice milling,nic_2025,106101,subclass,code,clean",
        "Rice mill and milling services,nic_2025,106101,subclass,code,paraphrase",
        "rice mill,nic_2025,106101,subclass,code,abbrev",
    ]
    raw = ("\n".join(lines) + "\n").encode("utf-8")
    expected_body = len(lines) - 1

    # Layout alone would mangle; gate must detect that shape.
    from app.services.ingestion.layout_ingest import ingest_with_layout_extractor

    layout_pre = ingest_with_layout_extractor(
        source_type="csv",
        filename="nic_positives_sample.csv",
        content=raw,
    )
    assert layout_pre.get("pages_grouped")
    assert ingest_csv._layout_csv_looks_misparsed(layout_pre, raw)

    pre = ingest_csv.ingest_bytes(raw, "nic_positives_sample.csv")
    df = pre["pages_grouped"][1][0]["df"]
    assert len(df) == expected_body
    assert list(df.columns)[:4] == [
        "value",
        "standard",
        "expected_code",
        "expected_level",
    ]
    assert not any(" | " in str(c) for c in df.columns)
    assert df.iloc[0, 0] == "Growing of tea"
    assert str(df.iloc[0]["expected_code"]) == "012701"


def test_excel_ingest_keeps_leading_body_rows():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Zones"
    ws.append(["Name", "Type", "Status", "Region"])
    ws.append(["North Zone Office", "Primary", "Active", "North"])
    ws.append(["South Zone Office", "Secondary", "Pending", "South"])
    buf = io.BytesIO()
    wb.save(buf)
    pre = ingest_excel.ingest_bytes(buf.getvalue(), "zones.xlsx")
    df = pre["pages_grouped"][1][0]["df"]
    assert len(df) == 2
    assert df.iloc[0, 0] == "North Zone Office"


def test_pdf_builder_untouched_for_same_grid():
    """PDF path still uses dataframe_from_extracted_rows (smoke import/call)."""
    rows = [
        ["Scheme name", "Beneficiaries", "Budget", "Year"],
        ["S1", 100, 2000, 2020],
    ]
    pdf_df = dataframe_from_extracted_rows(rows)
    assert len(pdf_df) == 1
    assert list(pdf_df.columns)[0] == "Scheme name"
