"""Upload-time normalize: legacy-font Hindi → Unicode (font-aware).

Legacy BIFF .xls is rewritten as a Unicode .xlsx; .xlsx/.xlsm that use Kruti
Dev / Chanakya fonts are converted in place. Does not change Excel extraction.
Call before dispatch_extraction so the existing openpyxl pipeline receives a
normal Unicode workbook.
"""
from __future__ import annotations

import hashlib
import io
import logging
import re
import zipfile
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import openpyxl
import xlrd
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.utils import get_column_letter
from xlrd import XL_CELL_BOOLEAN, XL_CELL_DATE, XL_CELL_EMPTY, XL_CELL_ERROR, XL_CELL_NUMBER, XL_CELL_TEXT
from xlrd.xldate import xldate_as_datetime

from app.services.ingestion.legacy_hindi_maps import chanakya_to_unicode, krutidev_to_unicode

logger = logging.getLogger(__name__)


class LegacyXlsError(ValueError):
    """Controlled convert failure → upload HTTP 400."""


@dataclass
class _ConvertStats:
    converted: int = 0
    unchanged: int = 0
    flagged: int = 0
    flagged_refs: list[str] = field(default_factory=list)
    legacy_fonts: set[str] = field(default_factory=set)
    sample_converted: list[tuple[str, int, int, str]] = field(default_factory=list)
    sample_nontext: list[tuple[str, int, int, Any]] = field(default_factory=list)
    # sheet -> list of (rlo, rhi, clo, chi) 0-based exclusive end (xlrd)
    merges: dict[str, list[tuple[int, int, int, int]]] = field(default_factory=dict)
    dims: dict[str, tuple[int, int]] = field(default_factory=dict)
    sheet_names: list[str] = field(default_factory=list)


def _is_xls_filename(filename: str) -> bool:
    name = (filename or "").lower()
    return name.endswith(".xls") and not name.endswith(".xlsx") and not name.endswith(".xlsm")


def _font_family(name: str) -> Optional[str]:
    """Return 'krutidev' | 'chanakya' | None (passthrough)."""
    n = re.sub(r"[\s_\-]+", "", (name or "").lower())
    if "kruti" in n:
        return "krutidev"
    if "chanakya" in n:
        return "chanakya"
    return None


def _font_name_for_index(book: xlrd.Book, font_index: int) -> Optional[str]:
    try:
        if font_index < 0 or font_index >= len(book.font_list):
            return None
        return book.font_list[font_index].name or ""
    except Exception:
        return None


def _effective_font_name(book: xlrd.Book, sheet: xlrd.sheet.Sheet, rowx: int, colx: int) -> Optional[str]:
    try:
        xfx = sheet.cell_xf_index(rowx, colx)
        xf = book.xf_list[xfx]
        return _font_name_for_index(book, xf.font_index)
    except Exception:
        return None


def _decode_span(text: str, font_name: Optional[str], stats: _ConvertStats, cell_ref: str) -> str:
    family = _font_family(font_name or "")
    if family is None:
        if font_name:
            # Known Latin / Unicode fonts — passthrough, count unchanged below.
            pass
        else:
            stats.flagged += 1
            if len(stats.flagged_refs) < 50:
                stats.flagged_refs.append(f"{cell_ref}:unreliable-font")
        return text

    stats.legacy_fonts.add(font_name or family)
    try:
        if family == "krutidev":
            out = krutidev_to_unicode(text)
        else:
            out = chanakya_to_unicode(text)
    except Exception as e:
        stats.flagged += 1
        if len(stats.flagged_refs) < 50:
            stats.flagged_refs.append(f"{cell_ref}:decode-error:{e}")
        return text
    return out


def _decode_rich_or_plain(
    book: xlrd.Book,
    sheet: xlrd.sheet.Sheet,
    rowx: int,
    colx: int,
    text: str,
    stats: _ConvertStats,
) -> tuple[str, bool]:
    """Return (decoded_text, was_converted)."""
    cell_ref = f"{sheet.name}!{get_column_letter(colx + 1)}{rowx + 1}"
    runlist = None
    try:
        runlist = sheet.rich_text_runlist_map.get((rowx, colx))
    except Exception:
        runlist = None

    if not runlist:
        font_name = _effective_font_name(book, sheet, rowx, colx)
        if _font_family(font_name or "") is None:
            stats.unchanged += 1
            return text, False
        decoded = _decode_span(text, font_name, stats, cell_ref)
        if decoded != text:
            stats.converted += 1
            if len(stats.sample_converted) < 5:
                stats.sample_converted.append((sheet.name, rowx, colx, decoded))
            return decoded, True
        stats.unchanged += 1
        return text, False

    # Rich text: offsets into the *original* string.
    xf_font = _effective_font_name(book, sheet, rowx, colx)
    runs = sorted(runlist, key=lambda t: t[0])
    parts: list[str] = []
    converted_any = False
    # Leading segment [0, first_offset) uses XF font if first offset > 0
    boundaries: list[tuple[int, Optional[str]]] = []
    if not runs or runs[0][0] > 0:
        boundaries.append((0, xf_font))
    for offset, font_index in runs:
        boundaries.append((offset, _font_name_for_index(book, font_index)))

    for i, (start, font_name) in enumerate(boundaries):
        end = boundaries[i + 1][0] if i + 1 < len(boundaries) else len(text)
        if start >= len(text) or start >= end:
            continue
        span = text[start:end]
        if _font_family(font_name or "") is None and font_name is None:
            stats.flagged += 1
            if len(stats.flagged_refs) < 50:
                stats.flagged_refs.append(f"{cell_ref}:rich-unreliable@{start}")
            parts.append(span)
            continue
        if _font_family(font_name or "") is None:
            parts.append(span)
            continue
        decoded = _decode_span(span, font_name, stats, f"{cell_ref}@{start}")
        if decoded != span:
            converted_any = True
        parts.append(decoded)

    out = "".join(parts)
    if converted_any:
        stats.converted += 1
        if len(stats.sample_converted) < 5:
            stats.sample_converted.append((sheet.name, rowx, colx, out))
    else:
        stats.unchanged += 1
    return out, converted_any


def _cell_python_value(book: xlrd.Book, sheet: xlrd.sheet.Sheet, rowx: int, colx: int, stats: _ConvertStats):
    cell = sheet.cell(rowx, colx)
    ctype = cell.ctype
    value = cell.value

    if ctype in (XL_CELL_EMPTY, XL_CELL_ERROR) or value == "":
        return None

    if ctype == XL_CELL_TEXT:
        text = str(value)
        if not text:
            return None
        decoded, _ = _decode_rich_or_plain(book, sheet, rowx, colx, text, stats)
        return decoded

    if ctype == XL_CELL_BOOLEAN:
        if len(stats.sample_nontext) < 3:
            stats.sample_nontext.append((sheet.name, rowx, colx, bool(value)))
        return bool(value)

    if ctype == XL_CELL_DATE:
        try:
            dt = xldate_as_datetime(value, book.datemode)
            if len(stats.sample_nontext) < 3:
                stats.sample_nontext.append((sheet.name, rowx, colx, dt))
            return dt
        except Exception:
            stats.flagged += 1
            if len(stats.flagged_refs) < 50:
                stats.flagged_refs.append(
                    f"{sheet.name}!{get_column_letter(colx + 1)}{rowx + 1}:bad-date"
                )
            return value

    if ctype == XL_CELL_NUMBER:
        # Cached formula results arrive as numbers too.
        num = value
        if isinstance(num, float) and num.is_integer():
            num = int(num)
        if len(stats.sample_nontext) < 3:
            stats.sample_nontext.append((sheet.name, rowx, colx, num))
        return num

    return value


def _write_xlsx(book: xlrd.Book, stats: _ConvertStats) -> bytes:
    wb_out = openpyxl.Workbook()
    # Remove default sheet; recreate in source order.
    default = wb_out.active
    wb_out.remove(default)

    for si in range(book.nsheets):
        sheet = book.sheet_by_index(si)
        name = sheet.name[:31] or f"Sheet{si + 1}"
        stats.sheet_names.append(name)
        ws = wb_out.create_sheet(title=name)
        stats.dims[name] = (sheet.nrows, sheet.ncols)

        # Build set of non-top-left merge slave cells (leave blank).
        merge_ranges = list(sheet.merged_cells or [])
        stats.merges[name] = list(merge_ranges)
        slave: set[tuple[int, int]] = set()
        for rlo, rhi, clo, chi in merge_ranges:
            for r in range(rlo, rhi):
                for c in range(clo, chi):
                    if r != rlo or c != clo:
                        slave.add((r, c))

        for rowx in range(sheet.nrows):
            for colx in range(sheet.ncols):
                if (rowx, colx) in slave:
                    continue
                val = _cell_python_value(book, sheet, rowx, colx, stats)
                if val is None:
                    continue
                ws.cell(row=rowx + 1, column=colx + 1, value=val)

        for rlo, rhi, clo, chi in merge_ranges:
            # openpyxl merge is inclusive; xlrd hi/chi exclusive.
            if rhi - rlo < 1 or chi - clo < 1:
                continue
            if rhi - rlo == 1 and chi - clo == 1:
                continue
            ws.merge_cells(
                start_row=rlo + 1,
                start_column=clo + 1,
                end_row=rhi,
                end_column=chi,
            )

    buf = io.BytesIO()
    wb_out.save(buf)
    return buf.getvalue()


def _self_check(xlsx_bytes: bytes, stats: _ConvertStats) -> None:
    try:
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=True)
    except Exception as e:
        raise LegacyXlsError(f"Normalized workbook failed to open: {e}") from e

    names = list(wb.sheetnames)
    if names != stats.sheet_names:
        raise LegacyXlsError(
            f"Sheet names mismatch after convert: got {names!r}, expected {stats.sheet_names!r}"
        )

    for name in names:
        ws = wb[name]
        exp_rows, exp_cols = stats.dims[name]
        # openpyxl max_row can be 1 for empty; compare only when source had content.
        if exp_rows > 0 and (ws.max_row or 0) < 1:
            raise LegacyXlsError(f"Sheet {name!r} has no rows after convert")

        exp_merges = {
            f"{get_column_letter(clo + 1)}{rlo + 1}:{get_column_letter(chi)}{rhi}"
            for rlo, rhi, clo, chi in stats.merges.get(name, [])
            if not (rhi - rlo == 1 and chi - clo == 1)
        }
        got_merges = {str(r) for r in ws.merged_cells.ranges}
        # Allow string form differences by normalizing via openpyxl parse — compare counts + coverage.
        if len(got_merges) != len(exp_merges):
            # Some writers normalize ranges; verify each expected top-left is covered.
            for rlo, rhi, clo, chi in stats.merges.get(name, []):
                if rhi - rlo == 1 and chi - clo == 1:
                    continue
                covered = False
                for mr in ws.merged_cells.ranges:
                    if (
                        mr.min_row == rlo + 1
                        and mr.min_col == clo + 1
                        and mr.max_row == rhi
                        and mr.max_col == chi
                    ):
                        covered = True
                        break
                if not covered:
                    raise LegacyXlsError(
                        f"Missing merge on {name!r}: "
                        f"{get_column_letter(clo + 1)}{rlo + 1}:{get_column_letter(chi)}{rhi}"
                    )

    for sheet_name, rowx, colx, expected in stats.sample_converted:
        ws = wb[sheet_name]
        got = ws.cell(row=rowx + 1, column=colx + 1).value
        if got != expected:
            raise LegacyXlsError(
                f"Converted cell mismatch at {sheet_name}!"
                f"{get_column_letter(colx + 1)}{rowx + 1}: {got!r} != {expected!r}"
            )

    for sheet_name, rowx, colx, expected in stats.sample_nontext:
        ws = wb[sheet_name]
        got = ws.cell(row=rowx + 1, column=colx + 1).value
        if got is None and expected is not None:
            raise LegacyXlsError(
                f"Non-text cell empty after convert at {sheet_name}!"
                f"{get_column_letter(colx + 1)}{rowx + 1}"
            )


def _convert_xls_bytes(content: bytes, original_filename: str) -> tuple[str, bytes]:
    try:
        fmt = xlrd.inspect_format(content=content)
    except Exception as e:
        raise LegacyXlsError(f"Cannot inspect spreadsheet format: {e}") from e

    if fmt != "xls":
        desc = xlrd.FILE_FORMAT_DESCRIPTIONS.get(fmt, fmt or "unknown")
        raise LegacyXlsError(
            f"File {original_filename!r} is not a legacy BIFF .xls workbook "
            f"(detected {desc}). Re-save or rename correctly before upload."
        )

    try:
        book = xlrd.open_workbook(file_contents=content, formatting_info=True)
    except Exception as e:
        raise LegacyXlsError(f"Cannot read legacy .xls workbook: {e}") from e

    stats = _ConvertStats()
    try:
        xlsx_bytes = _write_xlsx(book, stats)
        _self_check(xlsx_bytes, stats)
    except LegacyXlsError:
        raise
    except Exception as e:
        raise LegacyXlsError(f"Legacy .xls conversion failed: {e}") from e

    stem = Path(original_filename).stem or "upload"
    normalized_name = f"{stem}.xlsx"
    digest = hashlib.sha256(content).hexdigest()
    logger.info(
        "legacy_xls_normalize original=%r normalized=%r sha256=%s "
        "legacy_fonts=%s converted=%d unchanged=%d flagged=%d flagged_refs=%s",
        original_filename,
        normalized_name,
        digest,
        sorted(stats.legacy_fonts),
        stats.converted,
        stats.unchanged,
        stats.flagged,
        stats.flagged_refs[:20],
    )
    return normalized_name, xlsx_bytes


# ---------------------------------------------------------------------------
# .xlsx / .xlsm: same legacy-font detection, converted in place.
# ---------------------------------------------------------------------------

# Font names as they appear in styles.xml (<name val=…>) and rich-text runs
# (<rFont val=…>) in sharedStrings.xml.
_XML_FONT_NAME_RE = re.compile(rb'<(?:name|rFont)\s+val="([^"]*)"')
# Font that renders Unicode Devanagari; replaces a legacy cell font once its
# text has been converted, so the workbook also reads correctly when opened.
_UNICODE_DEVANAGARI_FONT = "Mangal"


def _is_xlsx_filename(filename: str) -> bool:
    name = (filename or "").lower()
    return name.endswith(".xlsx") or name.endswith(".xlsm")


def _xlsx_legacy_font_names(content: bytes) -> set[str]:
    """Cheap pre-check: Kruti Dev / Chanakya font names the package declares.

    Reads only styles.xml and sharedStrings.xml, so ordinary workbooks (the
    vast majority) skip the full load and are passed through byte-for-byte.
    """
    found: set[str] = set()
    try:
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            names = set(zf.namelist())
            for part in ("xl/styles.xml", "xl/sharedStrings.xml"):
                if part not in names:
                    continue
                for m in _XML_FONT_NAME_RE.finditer(zf.read(part)):
                    font = m.group(1).decode("utf-8", "replace")
                    if _font_family(font):
                        found.add(font)
    except zipfile.BadZipFile:
        # Not our job to validate the workbook; extraction reports bad files.
        return set()
    return found


def _looks_like_chanakya_glyphs(text: str) -> bool:
    """True for Chanakya-encoded Hindi in a cell styled with a non-legacy font.

    Chanakya stores Devanagari as Latin-1 letters (U+00A1–U+00FF), so text made
    mostly of them is glyph soup, not a European language. Kruti Dev uses plain
    ASCII letters and cannot be told apart from English this way.
    """
    chars = [ch for ch in text if not ch.isspace()]
    high = sum(1 for ch in chars if "\u00a1" <= ch <= "\u00ff")
    return high >= 3 and high * 10 >= len(chars) * 4


def _unicode_font_like(font):
    """Copy of *font* with a Unicode Devanagari face, other attributes kept."""
    new = copy(font)
    new.name = _UNICODE_DEVANAGARI_FONT
    return new


def _span_font(text: str, font_name: Optional[str], chanakya_fallback: Optional[str]) -> Optional[str]:
    """Legacy font to decode *text* with, or None to leave it as it is.

    A span styled with a legacy font uses that font. A span styled with an
    ordinary font, in a workbook that declares Chanakya, is decoded as Chanakya
    only when it is clearly Chanakya glyph soup (a mislabelled cell).
    """
    if _font_family(font_name or "") is not None:
        return font_name
    if chanakya_fallback and _looks_like_chanakya_glyphs(text):
        return chanakya_fallback
    return None


def _decode_xlsx_cell(
    cell, sheet_name: str, stats: _ConvertStats, chanakya_fallback: Optional[str] = None
) -> Optional[str]:
    """Return the converted text for *cell*, or None when nothing changed."""
    value = cell.value
    cell_font = cell.font.name if cell.font is not None else None
    cell_ref = f"{sheet_name}!{cell.coordinate}"

    if isinstance(value, CellRichText):
        parts: list[str] = []
        converted_any = False
        for block in value:
            if isinstance(block, TextBlock):
                text = block.text
                run_font = block.font.rFont if block.font is not None and block.font.rFont else cell_font
            else:
                text = str(block)
                run_font = cell_font
            font = _span_font(text, run_font, chanakya_fallback) if text else None
            if font is None:
                parts.append(text)
                continue
            decoded = _decode_span(text, font, stats, cell_ref)
            converted_any = converted_any or decoded != text
            parts.append(decoded)
        return "".join(parts) if converted_any else None

    if isinstance(value, str) and value:
        font = _span_font(value, cell_font, chanakya_fallback)
        if font is not None:
            decoded = _decode_span(value, font, stats, cell_ref)
            return decoded if decoded != value else None
    return None


def _convert_xlsx_bytes(content: bytes, filename: str, legacy_fonts: set[str]) -> tuple[str, bytes]:
    """Convert legacy-font text in an .xlsx/.xlsm to Unicode, keeping the file name.

    Cells are read with cached values (``data_only``), as the .xls path does, so
    formulas in a converted workbook become their last computed values.
    Workbooks with nothing to convert are returned unchanged.
    """
    keep_vba = filename.lower().endswith(".xlsm")
    try:
        wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, rich_text=True, keep_vba=keep_vba)
    except Exception as e:
        raise LegacyXlsError(f"Could not open workbook for legacy-font conversion: {e}") from e

    chanakya_fallback = next((f for f in sorted(legacy_fonts) if _font_family(f) == "chanakya"), None)
    stats = _ConvertStats()
    for ws in wb.worksheets:
        stats.sheet_names.append(ws.title)
        for row in ws.iter_rows():
            for cell in row:
                decoded = _decode_xlsx_cell(cell, ws.title, stats, chanakya_fallback)
                if decoded is None:
                    if isinstance(cell.value, (str, CellRichText)):
                        stats.unchanged += 1
                    continue
                cell.value = decoded
                if _font_family(cell.font.name or "") is not None:
                    cell.font = _unicode_font_like(cell.font)
                stats.converted += 1
                if len(stats.sample_converted) < 5:
                    stats.sample_converted.append((ws.title, cell.row - 1, cell.column - 1, decoded))

    if not stats.converted:
        return filename, content

    try:
        buf = io.BytesIO()
        wb.save(buf)
        out = buf.getvalue()
        check = openpyxl.load_workbook(io.BytesIO(out), data_only=True)
    except Exception as e:
        raise LegacyXlsError(f"Legacy-font .xlsx conversion failed: {e}") from e
    if list(check.sheetnames) != stats.sheet_names:
        raise LegacyXlsError("Sheet names changed during legacy-font .xlsx conversion")
    for sheet_name, rowx, colx, expected in stats.sample_converted:
        got = check[sheet_name].cell(row=rowx + 1, column=colx + 1).value
        if got != expected:
            raise LegacyXlsError(
                f"Converted cell mismatch at {sheet_name}!"
                f"{get_column_letter(colx + 1)}{rowx + 1}: {got!r} != {expected!r}"
            )

    logger.info(
        "legacy_xlsx_normalize filename=%r sha256=%s legacy_fonts=%s converted=%d "
        "unchanged=%d flagged=%d flagged_refs=%s",
        filename,
        hashlib.sha256(content).hexdigest(),
        sorted(stats.legacy_fonts),
        stats.converted,
        stats.unchanged,
        stats.flagged,
        stats.flagged_refs[:20],
    )
    return filename, out


def normalize_excel_upload(filename: str, content: bytes) -> tuple[str, bytes]:
    """Convert legacy-font (Kruti Dev / Chanakya) Hindi to Unicode at upload.

    - ``.xls``: always rewritten as a Unicode ``.xlsx``.
    - ``.xlsx`` / ``.xlsm``: converted in place when it uses a legacy font;
      otherwise returned unchanged.
    - Anything else: returned unchanged.

    Raises:
        LegacyXlsError: malformed, unsupported, or failed conversion.
    """
    if _is_xls_filename(filename):
        if not content:
            raise LegacyXlsError("Uploaded .xls file is empty")
        return _convert_xls_bytes(content, filename)
    if _is_xlsx_filename(filename) and content:
        legacy_fonts = _xlsx_legacy_font_names(content)
        if legacy_fonts:
            return _convert_xlsx_bytes(content, filename, legacy_fonts)
    return filename, content
