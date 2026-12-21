"""Tests for upload-time legacy .xls → Unicode .xlsx normalize."""
from __future__ import annotations

import io
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import openpyxl
import pytest
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.cell.text import InlineFont
from openpyxl.chart import BarChart, Reference
from openpyxl.formatting.rule import CellIsRule
from openpyxl.styles import Font
from openpyxl.workbook.defined_name import DefinedName
from openpyxl.worksheet.datavalidation import DataValidation

from app.services.ingestion import legacy_xls
from app.services.ingestion.legacy_hindi_maps import chanakya_to_unicode, krutidev_to_unicode
from app.services.ingestion.legacy_xls import (
    LegacyXlsError,
    _xlsx_cached_map,
    normalize_excel_upload,
)
from app.services.ingestion.wizard.extractor import TableExtractor

_LABOUR = Path(
    r"C:\Users\Sunny Rahul\Downloads\informationrequiredtransportlabourdeptt_\6.chap6c (labour).xls"
)
_TRANSPORT = Path(
    r"C:\Users\Sunny Rahul\Downloads\informationrequiredtransportlabourdeptt_\10.chap10(transport).xls"
)
_CHAP11_XLSX = Path(r"C:\Users\Sunny Rahul\Downloads\11.chap11 (1).xlsx")
_KRUTI_PHRASE = "dkj[kkuksa dh la[;k"
_CHANAKYA_PHRASE = "ÖæÚUÌ"


def _xlsx_bytes(build) -> bytes:
    wb = openpyxl.Workbook()
    build(wb)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _inject_zip_part(raw: bytes, name: str, data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            zout.writestr(item, zin.read(item.filename))
        zout.writestr(name, data)
    return out.getvalue()


def _replace_zip_part(raw: bytes, name: str, data: bytes) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin, zipfile.ZipFile(out, "w") as zout:
        for item in zin.infolist():
            payload = data if item.filename == name else zin.read(item.filename)
            zout.writestr(item, payload)
    return out.getvalue()


def _add_unsupported_relationship(raw: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin:
        rels = zin.read("xl/_rels/workbook.xml.rels")
        content_types = zin.read("[Content_Types].xml")
    root = ET.fromstring(rels)
    ns = "http://schemas.openxmlformats.org/package/2006/relationships"
    ET.SubElement(
        root,
        f"{{{ns}}}Relationship",
        {
            "Id": "rIdCustomXml",
            "Type": "http://schemas.openxmlformats.org/officeDocument/2006/relationships/customXml",
            "Target": "../customXml/item1.xml",
        },
    )
    types_root = ET.fromstring(content_types)
    ct_ns = "http://schemas.openxmlformats.org/package/2006/content-types"
    ET.SubElement(
        types_root,
        f"{{{ct_ns}}}Override",
        {
            "PartName": "/customXml/item1.xml",
            "ContentType": "application/xml",
        },
    )
    updated = _replace_zip_part(raw, "xl/_rels/workbook.xml.rels", ET.tostring(root))
    updated = _replace_zip_part(updated, "[Content_Types].xml", ET.tostring(types_root))
    return _inject_zip_part(updated, "customXml/item1.xml", b"<root/>")


def _with_cached_formula(raw: bytes) -> bytes:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin:
        sheet = zin.read("xl/worksheets/sheet1.xml").decode()
    sheet = sheet.replace("<f>A1+1</f>", "<f>A1+1</f><v>11</v>")
    sheet = sheet.replace("<f>A1+1</f><v />", "<f>A1+1</f><v>11</v>")
    return _replace_zip_part(raw, "xl/worksheets/sheet1.xml", sheet.encode())


def test_non_xls_passthrough():
    name, data = normalize_excel_upload("table.xlsx", b"not-really-xlsx")
    assert name == "table.xlsx"
    assert data == b"not-really-xlsx"


def test_pdf_and_csv_passthrough():
    pdf = b"%PDF-1.4 fake"
    csv = b"name,value\nfoo,1\n"
    assert normalize_excel_upload("report.pdf", pdf) == ("report.pdf", pdf)
    assert normalize_excel_upload("table.csv", csv) == ("table.csv", csv)


def test_reject_xlsx_renamed_as_xls():
    wb = openpyxl.Workbook()
    wb.active["A1"] = "hello"
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(LegacyXlsError, match="not a legacy BIFF"):
        normalize_excel_upload("renamed.xls", buf.getvalue())


def test_reject_empty_xls_name():
    with pytest.raises(LegacyXlsError, match="empty"):
        normalize_excel_upload("empty.xls", b"")


def test_plain_xlsx_passthrough_same_bytes():
    def build(wb):
        ws = wb.active
        ws["A1"] = "कारखानों की संख्या"
        ws["A1"].font = Font(name="Mangal")
        ws["B1"] = "Hello"
        ws["B1"].font = Font(name="Calibri")

    raw = _xlsx_bytes(build)
    name, data = normalize_excel_upload("plain.xlsx", raw)
    assert name == "plain.xlsx"
    assert data == raw


def test_xlsx_krutidev_cell_converts():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")

    raw = _xlsx_bytes(build)
    name, data = normalize_excel_upload("kruti.xlsx", raw)
    assert name == "kruti.xlsx"
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)


def test_xlsx_chanakya_cell_converts():
    def build(wb):
        ws = wb.active
        ws["A1"] = _CHANAKYA_PHRASE
        ws["A1"].font = Font(name="Chanakya")

    raw = _xlsx_bytes(build)
    _name, data = normalize_excel_upload("chanakya.xlsx", raw)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == chanakya_to_unicode(_CHANAKYA_PHRASE)


def test_xlsx_mixed_workbook_converts_only_legacy_cell():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")
        ws["B1"] = "Keep me"
        ws["B1"].font = Font(name="Calibri")
        ws["C1"] = 42

    raw = _xlsx_bytes(build)
    _name, data = normalize_excel_upload("mixed.xlsx", raw)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    assert wb.active["B1"].value == "Keep me"
    assert wb.active["C1"].value == 42


def test_xlsx_rich_text_converts_only_legacy_runs():
    def build(wb):
        ws = wb.active
        ws["A1"].font = Font(name="Calibri")
        ws["A1"] = CellRichText(
            TextBlock(InlineFont(rFont="Kruti Dev 010"), _KRUTI_PHRASE),
            TextBlock(InlineFont(rFont="Calibri"), "Hello"),
            TextBlock(InlineFont(rFont="Mangal"), "हिन्दी"),
        )

    raw = _xlsx_bytes(build)
    _name, data = normalize_excel_upload("rich.xlsx", raw)
    wb = openpyxl.load_workbook(io.BytesIO(data), rich_text=True)
    value = wb.active["A1"].value
    assert isinstance(value, CellRichText)
    runs = list(value)
    assert runs[0].text == krutidev_to_unicode(_KRUTI_PHRASE)
    assert runs[0].font.rFont == "Kruti Dev 010"
    assert runs[1].text == "Hello"
    assert runs[1].font.rFont == "Calibri"
    assert runs[2].text == "हिन्दी"
    assert runs[2].font.rFont == "Mangal"


def test_xlsx_explicit_calibri_run_does_not_inherit_krutidev():
    def build(wb):
        ws = wb.active
        ws["A1"].font = Font(name="Kruti Dev 010")
        ws["A1"] = CellRichText(
            TextBlock(InlineFont(rFont="Calibri"), _KRUTI_PHRASE),
            TextBlock(InlineFont(b=True), _KRUTI_PHRASE),
        )

    raw = _xlsx_bytes(build)
    _name, data = normalize_excel_upload("inherit.xlsx", raw)
    wb = openpyxl.load_workbook(io.BytesIO(data), rich_text=True)
    runs = list(wb.active["A1"].value)
    assert runs[0].text == _KRUTI_PHRASE
    assert runs[0].font.rFont == "Calibri"
    assert runs[1].text == krutidev_to_unicode(_KRUTI_PHRASE)


def test_xlsx_rich_text_unreadable_returns_original(monkeypatch):
    def build(wb):
        ws = wb.active
        ws["A1"] = CellRichText(
            TextBlock(InlineFont(rFont="Kruti Dev 010"), _KRUTI_PHRASE),
            TextBlock(InlineFont(rFont="Calibri"), "Hello"),
        )

    raw = _xlsx_bytes(build)
    monkeypatch.setattr(legacy_xls, "_xlsx_loaded_has_rich_text", lambda _wb: False)
    name, data = normalize_excel_upload("rich.xlsx", raw)
    assert name == "rich.xlsx"
    assert data == raw


def test_xlsx_conversion_exception_returns_original(monkeypatch):
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")

    raw = _xlsx_bytes(build)

    def boom(*_args, **_kwargs):
        raise RuntimeError("serialize failed")

    monkeypatch.setattr(legacy_xls, "_xlsx_features_preserved", boom)
    name, data = normalize_excel_upload("kruti.xlsx", raw)
    assert name == "kruti.xlsx"
    assert data == raw


def test_xlsx_unsupported_relationship_skips_conversion():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")

    raw = _add_unsupported_relationship(_xlsx_bytes(build))
    name, data = normalize_excel_upload("unsafe.xlsx", raw)
    assert name == "unsafe.xlsx"
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    with zipfile.ZipFile(io.BytesIO(raw)) as orig, zipfile.ZipFile(io.BytesIO(data)) as new:
        assert orig.read("customXml/item1.xml") == new.read("customXml/item1.xml")
        assert orig.read("xl/_rels/workbook.xml.rels") == new.read("xl/_rels/workbook.xml.rels")


def test_xlsx_image_package_skips_conversion():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")

    raw = _inject_zip_part(_xlsx_bytes(build), "xl/media/image1.png", b"fakepng")
    name, data = normalize_excel_upload("image.xlsx", raw)
    assert name == "image.xlsx"
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    with zipfile.ZipFile(io.BytesIO(raw)) as orig, zipfile.ZipFile(io.BytesIO(data)) as new:
        assert orig.read("xl/media/image1.png") == new.read("xl/media/image1.png")


def _assert_feature_preserved(raw: bytes, checker) -> None:
    name, data = normalize_excel_upload("features.xlsx", raw)
    assert name == "features.xlsx"
    assert data != raw
    checker(data)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)


def test_xlsx_chart_preserved_or_original():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")
        ws["B1"] = 1
        ws["B2"] = 2
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=2))
        ws.add_chart(chart, "D2")

    raw = _xlsx_bytes(build)

    def checker(data: bytes) -> None:
        wb = openpyxl.load_workbook(io.BytesIO(data))
        assert len(wb.active._charts) == 1
        with zipfile.ZipFile(io.BytesIO(raw)) as orig, zipfile.ZipFile(io.BytesIO(data)) as new:
            orig_charts = sorted(n for n in orig.namelist() if n.startswith("xl/charts/"))
            new_charts = sorted(n for n in new.namelist() if n.startswith("xl/charts/"))
            assert orig_charts and new_charts
            assert [orig.read(n) for n in orig_charts] == [new.read(n) for n in new_charts]
            assert "drawing" in orig.read("xl/worksheets/_rels/sheet1.xml.rels").decode()
            assert "drawing" in new.read("xl/worksheets/_rels/sheet1.xml.rels").decode()

    _assert_feature_preserved(raw, checker)


def test_xlsx_conditional_formatting_preserved_or_original():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")
        ws["B1"] = 5
        ws.conditional_formatting.add("B1:B1", CellIsRule(operator="greaterThan", formula=["0"]))

    raw = _xlsx_bytes(build)

    def checker(data: bytes) -> None:
        wb = openpyxl.load_workbook(io.BytesIO(data))
        ranges = [str(item.sqref).replace("$", "").upper() for item in wb.active.conditional_formatting]
        assert ranges in (["B1"], ["B1:B1"])

    _assert_feature_preserved(raw, checker)


def test_xlsx_data_validation_preserved_or_original():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")
        dv = DataValidation(type="whole", operator="greaterThan", formula1="0")
        dv.add("B1:B2")
        ws.add_data_validation(dv)

    raw = _xlsx_bytes(build)

    def checker(data: bytes) -> None:
        wb = openpyxl.load_workbook(io.BytesIO(data))
        assert [str(dv.sqref) for dv in wb.active.data_validations.dataValidation] == ["B1:B2"]

    _assert_feature_preserved(raw, checker)


def test_xlsx_named_range_preserved_or_original():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")
        ws["B1"] = 7
        wb.defined_names.add(DefinedName(name="MyRange", attr_text="Sheet!$B$1"))

    raw = _xlsx_bytes(build)

    def checker(data: bytes) -> None:
        wb = openpyxl.load_workbook(io.BytesIO(data))
        assert "MyRange" in wb.defined_names
        assert wb.defined_names["MyRange"].attr_text == "Sheet!$B$1"

    _assert_feature_preserved(raw, checker)


def test_xlsx_external_link_preserved_or_original():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")

    raw = _xlsx_bytes(build)
    raw = _inject_zip_part(
        raw,
        "xl/externalLinks/externalLink1.xml",
        (
            b'<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
            b'<externalLink xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            b'<externalBook xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships" r:id="rId1"/>'
            b"</externalLink>"
        ),
    )

    def checker(data: bytes) -> None:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            assert any(name.startswith("xl/externalLinks/") for name in archive.namelist())

    name, data = normalize_excel_upload("links.xlsx", raw)
    assert name == "links.xlsx"
    assert data != raw
    checker(data)
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)


def test_xlsx_formula_preserved_on_successful_conversion():
    def build(wb):
        ws = wb.active
        ws["A1"] = 10
        ws["B1"] = "=A1+1"
        ws["C1"] = _KRUTI_PHRASE
        ws["C1"].font = Font(name="Kruti Dev 010")

    raw = _xlsx_bytes(build)
    _name, data = normalize_excel_upload("formula.xlsx", raw)
    if data == raw:
        pytest.fail("formula workbook without cached values should convert")
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    assert wb.active["B1"].value == "=A1+1"
    assert wb.active["C1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    cached = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    original_cached = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    assert cached.active["B1"].value == original_cached.active["B1"].value


def test_xlsx_cached_formula_values_are_kept_on_conversion():
    def build(wb):
        ws = wb.active
        ws["A1"] = 10
        ws["B1"] = "=A1+1"
        ws["C1"] = _KRUTI_PHRASE
        ws["C1"].font = Font(name="Kruti Dev 010")

    raw = _with_cached_formula(_xlsx_bytes(build))
    cached = openpyxl.load_workbook(io.BytesIO(raw), data_only=True)
    assert cached.active["B1"].value == 11
    name, data = normalize_excel_upload("cached.xlsx", raw)
    assert name == "cached.xlsx"
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=False)
    assert wb.active["B1"].value == "=A1+1"
    assert wb.active["C1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    converted_cached = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    assert converted_cached.active["B1"].value == 11


def test_xlsx_ordinary_extraction_matches_original():
    raw = _xlsx_bytes(
        lambda wb: (
            wb.active.append(
                ["Serial Number", "Table Name", "Variables (Summary)", "Unit of Observation"]
            ),
            wb.active.append([1, "Scheme Summary", "Scheme name", "Scheme"]),
            wb.active.append([2, "KPI Monitoring", "Applications", "District"]),
        )
    )
    _name, normalized = normalize_excel_upload("inventory.xlsx", raw)
    assert normalized == raw
    original_tables = TableExtractor(skip_llm=True).extract_from_file(raw, "inventory.xlsx")
    normalized_tables = TableExtractor(skip_llm=True).extract_from_file(
        normalized, "inventory.xlsx"
    )
    assert original_tables == normalized_tables


def test_xlsx_mixed_extraction_keeps_unconverted_cells():
    def build(wb):
        ws = wb.active
        ws.append(["Heading", "Value"])
        ws.append([_KRUTI_PHRASE, "Keep me"])
        ws["A2"].font = Font(name="Kruti Dev 010")
        ws["B2"].font = Font(name="Calibri")

    raw = _xlsx_bytes(build)
    _name, data = normalize_excel_upload("mixed-extract.xlsx", raw)
    original = openpyxl.load_workbook(io.BytesIO(raw))
    converted = openpyxl.load_workbook(io.BytesIO(data))
    assert converted.active["B2"].value == original.active["B2"].value
    assert converted.active["A1"].value == original.active["A1"].value
    assert converted.active["B1"].value == original.active["B1"].value
    assert data != raw
    assert converted.active["A2"].value == krutidev_to_unicode(_KRUTI_PHRASE)


@pytest.mark.skipif(not _LABOUR.is_file(), reason="labour sample .xls not on disk")
def test_labour_xls_converts_unicode_and_merges():
    raw = _LABOUR.read_bytes()
    name, data = normalize_excel_upload(_LABOUR.name, raw)
    assert name == "6.chap6c (labour).xlsx"

    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    assert wb.sheetnames[0] == "6.2"
    ws = wb["6.2"]
    assert "श्रम" in str(ws["A1"].value or "")
    assert "उद्योग" in str(ws["A2"].value or "")
    # Merges restored (top-left holds value; slaves blank in grid via merge)
    assert any(str(r).startswith("A1:") for r in ws.merged_cells.ranges)


@pytest.mark.skipif(not _TRANSPORT.is_file(), reason="transport sample .xls not on disk")
def test_transport_xls_chanakya_headers():
    name, data = normalize_excel_upload(_TRANSPORT.name, _TRANSPORT.read_bytes())
    assert name.endswith(".xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    ws = wb[wb.sheetnames[0]]
    assert "परिवहन" in str(ws["A1"].value or "")
    assert "वाहन" in str(ws["B4"].value or "")


def _with_shared_strings(raw: bytes, shared: list[str], cells: dict[str, int]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin:
        sheet = zin.read("xl/worksheets/sheet1.xml").decode()
        content_types = zin.read("[Content_Types].xml").decode()
        rels = zin.read("xl/_rels/workbook.xml.rels").decode()
    for coord, index in cells.items():
        sheet = sheet.replace(
            f'<c r="{coord}" s="1" t="inlineStr"><is><t>{shared[index]}</t></is></c>',
            f'<c r="{coord}" s="1" t="s"><v>{index}</v></c>',
        )
        # Font style ids differ across cells; match any style attribute.
        sheet = sheet.replace(
            f'<c r="{coord}" t="inlineStr"><is><t>{shared[index]}</t></is></c>',
            f'<c r="{coord}" t="s"><v>{index}</v></c>',
        )
    sst_items = "".join(f"<si><t>{text}</t></si>" for text in shared)
    sst = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<sst xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main" '
        f'count="{len(cells)}" uniqueCount="{len(shared)}">{sst_items}</sst>'
    )
    if "sharedStrings" not in content_types:
        content_types = content_types.replace(
            "</Types>",
            '<Override PartName="/xl/sharedStrings.xml" '
            'ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml"/>'
            "</Types>",
        )
    if "sharedStrings" not in rels:
        rels = rels.replace(
            "</Relationships>",
            '<Relationship Id="rIdSharedStrings" '
            'Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings" '
            'Target="sharedStrings.xml"/></Relationships>',
        )
    updated = _replace_zip_part(raw, "xl/worksheets/sheet1.xml", sheet.encode())
    updated = _replace_zip_part(updated, "[Content_Types].xml", content_types.encode())
    updated = _replace_zip_part(updated, "xl/_rels/workbook.xml.rels", rels.encode())
    return _inject_zip_part(updated, "xl/sharedStrings.xml", sst.encode())


def test_xlsx_shared_string_splits_when_fonts_differ():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")
        ws["B1"] = _KRUTI_PHRASE
        ws["B1"].font = Font(name="Calibri")

    raw = _with_shared_strings(_xlsx_bytes(build), [_KRUTI_PHRASE], {"A1": 0, "B1": 0})
    original = openpyxl.load_workbook(io.BytesIO(raw))
    assert original.active["A1"].value == _KRUTI_PHRASE
    assert original.active["B1"].value == _KRUTI_PHRASE
    _name, data = normalize_excel_upload("shared.xlsx", raw)
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    assert wb.active["B1"].value == _KRUTI_PHRASE


def test_xlsx_extra_metadata_part_does_not_block_conversion():
    def build(wb):
        ws = wb.active
        ws["A1"] = _KRUTI_PHRASE
        ws["A1"].font = Font(name="Kruti Dev 010")

    raw = _inject_zip_part(_xlsx_bytes(build), "xl/metadata", b"google-metadata")
    with zipfile.ZipFile(io.BytesIO(raw), "r") as zin:
        content_types = zin.read("[Content_Types].xml").decode()
        rels = zin.read("xl/_rels/workbook.xml.rels").decode()
    content_types = content_types.replace(
        "</Types>",
        '<Override PartName="/xl/metadata" ContentType="application/binary"/></Types>',
    )
    rels = rels.replace(
        "</Relationships>",
        '<Relationship Id="rIdMetadata" '
        'Type="http://customschemas.google.com/relationships/workbookmetadata" '
        'Target="metadata"/></Relationships>',
    )
    raw = _replace_zip_part(raw, "[Content_Types].xml", content_types.encode())
    raw = _replace_zip_part(raw, "xl/_rels/workbook.xml.rels", rels.encode())
    _name, data = normalize_excel_upload("metadata.xlsx", raw)
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data))
    assert wb.active["A1"].value == krutidev_to_unicode(_KRUTI_PHRASE)
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        assert archive.read("xl/metadata") == b"google-metadata"


@pytest.mark.skipif(not _CHAP11_XLSX.is_file(), reason="chap11 sample .xlsx not on disk")
def test_chap11_xlsx_converts_unicode_and_keeps_caches():
    raw = _CHAP11_XLSX.read_bytes()
    name, data = normalize_excel_upload(_CHAP11_XLSX.name, raw)
    assert name == _CHAP11_XLSX.name
    assert data != raw
    wb = openpyxl.load_workbook(io.BytesIO(data), rich_text=True)
    assert "शिक्षा" in str(wb["11.1"]["A1"].value or "")
    assert str(wb["11.1"]["A3"].value or "") == "वर्ष"
    assert str(wb["11.1"]["B3"].value or "") == "कुल जनसंख्या"
    assert wb["11.1"]["H1"].value == "XI. EDUCATION"
    assert _xlsx_cached_map(raw) == _xlsx_cached_map(data)
    with zipfile.ZipFile(io.BytesIO(raw)) as orig, zipfile.ZipFile(io.BytesIO(data)) as new:
        assert orig.read("xl/metadata") == new.read("xl/metadata")
        assert orig.read("xl/calcChain.xml") == new.read("xl/calcChain.xml")
        assert orig.read("xl/styles.xml") == new.read("xl/styles.xml")
