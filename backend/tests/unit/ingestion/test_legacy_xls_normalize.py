"""Tests for upload-time legacy .xls → Unicode .xlsx normalize."""
from __future__ import annotations

import io
import re

import openpyxl
import pytest
from openpyxl.styles import Font

from app.services.ingestion.legacy_xls import LegacyXlsError, normalize_excel_upload
from tests.support.paths import E2E_CASES_DIR

_HINDI = E2E_CASES_DIR / "hindi"
_LABOUR = _HINDI / "labour-chap6c" / "6.chap6c (labour).xls"
_TRANSPORT = _HINDI / "transport-chap10" / "10.chap10(transport).xls"


def test_non_xls_passthrough():
    name, data = normalize_excel_upload("table.xlsx", b"not-really-xlsx")
    assert name == "table.xlsx"
    assert data == b"not-really-xlsx"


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


def test_transport_xls_chanakya_headers():
    name, data = normalize_excel_upload(_TRANSPORT.name, _TRANSPORT.read_bytes())
    assert name.endswith(".xlsx")
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    ws = wb[wb.sheetnames[0]]
    assert "परिवहन" in str(ws["A1"].value or "")
    assert "वाहन" in str(ws["B4"].value or "")


# -- .xlsx / .xlsm (#161) ----------------------------------------------------
_CHAP11 = _HINDI / "chap11" / "11.chap11.xlsx"
_LEGACY_RESIDUE = re.compile("[\u00a1-\u00ff]")
_DEVANAGARI = re.compile("[\u0900-\u097f]")


def _xlsx_bytes(wb: openpyxl.Workbook) -> bytes:
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_plain_xlsx_passthrough_byte_for_byte():
    wb = openpyxl.Workbook()
    wb.active["A1"] = "Café total"  # Latin-1 letters, ordinary font
    raw = _xlsx_bytes(wb)
    assert normalize_excel_upload("plain.xlsx", raw) == ("plain.xlsx", raw)


def test_xlsx_kruti_dev_cell_converted_in_place():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws["A1"] = "Hkkjr"
    ws["A1"].font = Font(name="Kruti Dev 010", bold=True)
    ws["B1"] = "Total"
    ws["C1"] = 42
    name, data = normalize_excel_upload("kruti.xlsx", _xlsx_bytes(wb))
    assert name == "kruti.xlsx"

    out = openpyxl.load_workbook(io.BytesIO(data)).active
    assert out["A1"].value == "भारत"
    # Converted cell gets a Unicode font; other font attributes are kept.
    assert out["A1"].font.name == "Mangal"
    assert out["A1"].font.bold
    assert out["B1"].value == "Total"
    assert out["C1"].value == 42


def test_xlsx_legacy_font_declared_but_unused_passthrough():
    wb = openpyxl.Workbook()
    wb.active["A1"] = "Total"
    wb.active["A2"].font = Font(name="Chanakya")  # styled, but empty
    raw = _xlsx_bytes(wb)
    assert normalize_excel_upload("unused.xlsx", raw) == ("unused.xlsx", raw)


def test_chap11_xlsx_converts_rich_text_and_mislabelled_cells():
    name, data = normalize_excel_upload(_CHAP11.name, _CHAP11.read_bytes())
    assert name == "11.chap11.xlsx"

    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    ws = wb["11.1"]
    assert "दिल्ली में साक्षरता" in ws["A2"].value
    # Rich text: a Chanakya run followed by a Kruti Dev run.
    assert ws["B3"].value == "कुल जनसंख्या"
    # Chanakya text in a cell styled Arial is still converted.
    assert _DEVANAGARI.search(ws["D3"].value)

    residue = [
        f"{s.title}!{c.coordinate}"
        for s in wb.worksheets
        for row in s.iter_rows()
        for c in row
        if isinstance(c.value, str) and not _DEVANAGARI.search(c.value) and _LEGACY_RESIDUE.search(c.value)
    ]
    assert residue == []
