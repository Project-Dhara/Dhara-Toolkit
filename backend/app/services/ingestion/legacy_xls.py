"""Upload-time normalize: legacy Hindi fonts → Unicode (font-aware).

``.xls`` is rewritten as Unicode ``.xlsx``. ``.xlsx`` keeps the original package
and rewrites only Kruti Dev or Chanakya text.
Does not change Excel extraction. Call before dispatch_extraction so the
existing openpyxl pipeline receives a normal workbook.
"""
from __future__ import annotations

import hashlib
import io
import logging
import posixpath
import re
import zipfile
from copy import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional
from xml.etree import ElementTree as ET

import openpyxl
import xlrd
from openpyxl.cell.rich_text import CellRichText, TextBlock
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.formula import ArrayFormula, DataTableFormula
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


_XLSX_SAFE_REL_TYPES = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument",
        "http://schemas.openxmlformats.org/package/2006/relationships/metadata/core-properties",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/extended-properties",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/custom-properties",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/theme",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/sharedStrings",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLink",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLinkPath",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/table",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/calcChain",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/printerSettings",
    }
)
_XLSX_SAFE_CONTENT_TYPES = frozenset(
    {
        "application/vnd.openxmlformats-package.relationships+xml",
        "application/xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.styles+xml",
        "application/vnd.openxmlformats-officedocument.theme+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sharedStrings+xml",
        "application/vnd.openxmlformats-officedocument.drawing+xml",
        "application/vnd.openxmlformats-officedocument.drawingml.chart+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.externalLink+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.comments+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.table+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.calcChain+xml",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.printerSettings",
        "application/vnd.openxmlformats-package.core-properties+xml",
        "application/vnd.openxmlformats-officedocument.extended-properties+xml",
        "application/vnd.openxmlformats-officedocument.custom-properties+xml",
    }
)
_XLSX_UNSAFE_NAME_MARKERS = (
    "xl/media/",
    "xl/pivottables/",
    "xl/pivotcache/",
    "xl/pivotcache/",
    "customxml/",
    "vbaproject",
    "xl/slicers/",
    "xl/embeddings/",
    "xl/activex/",
    "xl/ctrlprops/",
)
_XLSX_FEATURE_REL_TYPES = frozenset(
    {
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/drawing",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/chart",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLink",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/externalLinkPath",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/comments",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/table",
        "http://schemas.openxmlformats.org/officeDocument/2006/relationships/hyperlink",
    }
)
_XLSX_UNSAFE_DRAWING_TAGS = frozenset({"pic", "sp", "cxnsp", "contentpart", "grpsp"})


def _is_xlsx_filename(filename: str) -> bool:
    return (filename or "").lower().endswith(".xlsx")


def _xml_local(tag: str) -> str:
    return tag.rsplit("}", 1)[-1].lower()


def _xlsx_decode_text(text: str, font_name: Optional[str]) -> str:
    family = _font_family(font_name or "")
    if family == "krutidev":
        return krutidev_to_unicode(text)
    if family == "chanakya":
        return chanakya_to_unicode(text)
    return text


def _xlsx_cell_font_name(cell: Any) -> Optional[str]:
    try:
        font = cell.font
        name = getattr(font, "name", None) if font is not None else None
        return name or None
    except Exception:
        return None


def _xlsx_run_font_name(run: Any, cell_font: Optional[str]) -> Optional[str]:
    if isinstance(run, TextBlock):
        font = run.font
        rfont = getattr(font, "rFont", None) if font is not None else None
        if rfont:
            return rfont
        return cell_font
    return cell_font


def _xlsx_is_formula_value(value: Any) -> bool:
    if isinstance(value, (ArrayFormula, DataTableFormula)):
        return True
    return isinstance(value, str) and value.startswith("=")


def _xlsx_plain_text(value: Any) -> str:
    if isinstance(value, CellRichText):
        return str(value)
    return "" if value is None else str(value)


def _xlsx_run_signature(value: Any) -> list[tuple[str, Optional[str], Any]]:
    if not isinstance(value, CellRichText):
        return []
    signature = []
    for run in value:
        if isinstance(run, TextBlock):
            font = run.font
            signature.append(
                (
                    run.text or "",
                    getattr(font, "rFont", None) if font is not None else None,
                    (
                        getattr(font, "b", None),
                        getattr(font, "i", None),
                        getattr(font, "sz", None),
                        getattr(font, "u", None),
                    )
                    if font is not None
                    else None,
                )
            )
        else:
            signature.append((str(run), None, None))
    return signature


def _xlsx_package_has_rich_text(archive: zipfile.ZipFile) -> bool:
    for name in archive.namelist():
        lower = name.lower()
        if lower == "xl/sharedstrings.xml" or (
            lower.startswith("xl/worksheets/sheet") and lower.endswith(".xml")
        ):
            xml = archive.read(name)
            if b"<r>" in xml or b"<r " in xml or b"<rPr" in xml or b"<rPr>" in xml:
                return True
    return False


def _xlsx_loaded_has_rich_text(wb: openpyxl.Workbook) -> bool:
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if isinstance(cell.value, CellRichText):
                    return True
    return False


def _xlsx_drawing_unsafe(xml_bytes: bytes) -> bool:
    try:
        root = ET.fromstring(xml_bytes)
    except ET.ParseError:
        return True
    for node in root.iter():
        if _xml_local(node.tag) in _XLSX_UNSAFE_DRAWING_TAGS:
            return True
    return False


def _xlsx_rels_base(rels_name: str) -> str:
    # xl/worksheets/_rels/sheet1.xml.rels -> xl/worksheets
    parent = posixpath.dirname(rels_name)
    if posixpath.basename(parent) == "_rels":
        return posixpath.dirname(parent)
    return parent


def _xlsx_resolve_target(base: str, target: str) -> str:
    if not target:
        return ""
    if target.startswith("/"):
        return target.lstrip("/")
    return posixpath.normpath(posixpath.join(base, target)).replace("\\", "/")


def _xlsx_iter_relationships(archive: zipfile.ZipFile) -> list[tuple[str, str, str]]:
    found: list[tuple[str, str, str]] = []
    for name in archive.namelist():
        if not name.lower().endswith(".rels"):
            continue
        try:
            root = ET.fromstring(archive.read(name))
        except ET.ParseError:
            found.append((name, "", ""))
            continue
        base = _xlsx_rels_base(name)
        for node in root:
            if _xml_local(node.tag) != "relationship":
                continue
            rel_type = node.attrib.get("Type") or ""
            target = node.attrib.get("Target") or ""
            mode = (node.attrib.get("TargetMode") or "").lower()
            resolved = target if mode == "external" else _xlsx_resolve_target(base, target)
            found.append((name, rel_type, resolved))
    return found


def _xlsx_content_types(archive: zipfile.ZipFile) -> tuple[set[str], set[str]]:
    defaults: set[str] = set()
    overrides: set[str] = set()
    root = ET.fromstring(archive.read("[Content_Types].xml"))
    for node in root:
        local = _xml_local(node.tag)
        content_type = node.attrib.get("ContentType") or ""
        if local == "default":
            defaults.add(content_type)
        elif local == "override":
            overrides.add(content_type)
    return defaults, overrides


def _xlsx_package_unsafe_reason(content: bytes) -> Optional[str]:
    try:
        archive = zipfile.ZipFile(io.BytesIO(content))
    except zipfile.BadZipFile:
        return "not-zip"
    with archive:
        names = archive.namelist()
        lowered = [name.replace("\\", "/").lower() for name in names]
        if "[content_types].xml" not in lowered or "xl/workbook.xml" not in lowered:
            return "missing-workbook"
        for name in lowered:
            if any(marker in name for marker in _XLSX_UNSAFE_NAME_MARKERS):
                return f"unsafe-part:{name}"
            if name.startswith("xl/media/"):
                return "media"
        try:
            defaults, overrides = _xlsx_content_types(archive)
        except Exception:
            return "content-types"
        for content_type in defaults | overrides:
            if content_type not in _XLSX_SAFE_CONTENT_TYPES:
                return f"content-type:{content_type}"
            lowered_type = content_type.lower()
            if any(token in lowered_type for token in ("image/", "pivot", "customxml", "vbaproject", "oleobject")):
                return f"content-type:{content_type}"
        for rels_name, rel_type, target in _xlsx_iter_relationships(archive):
            if not rel_type:
                return f"rels:{rels_name}"
            if rel_type not in _XLSX_SAFE_REL_TYPES:
                return f"rel-type:{rel_type}"
            target_lower = target.replace("\\", "/").lower()
            if "media/" in target_lower or "pivot" in target_lower or "customxml" in target_lower:
                return f"rel-target:{target}"
        for name in names:
            lower = name.replace("\\", "/").lower()
            if lower.startswith("xl/drawings/drawing") and lower.endswith(".xml"):
                if _xlsx_drawing_unsafe(archive.read(name)):
                    return f"drawing:{name}"
            if lower.startswith("xl/charts/chart") and lower.endswith(".xml"):
                try:
                    ET.fromstring(archive.read(name))
                except ET.ParseError:
                    return f"chart:{name}"
    return None


def _xlsx_feature_relationships(content: bytes) -> set[tuple[str, str]]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return {
            (rel_type, target)
            for _rels_name, rel_type, target in _xlsx_iter_relationships(archive)
            if rel_type in _XLSX_FEATURE_REL_TYPES
        }


def _xlsx_feature_content_types(content: bytes) -> set[str]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        _defaults, overrides = _xlsx_content_types(archive)
    feature_tokens = ("drawing", "chart", "externalLink", "comments", "table")
    return {item for item in overrides if any(token in item for token in feature_tokens)}


def _xlsx_part_names(content: bytes, prefix: str) -> list[str]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        return sorted(
            name.replace("\\", "/")
            for name in archive.namelist()
            if name.replace("\\", "/").lower().startswith(prefix)
        )


def _xlsx_chart_payloads(content: bytes) -> list[bytes]:
    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        names = sorted(
            name
            for name in archive.namelist()
            if name.replace("\\", "/").lower().startswith("xl/charts/chart")
            and name.lower().endswith(".xml")
        )
        return [archive.read(name) for name in names]


def _xlsx_formula_map(wb: openpyxl.Workbook) -> dict[tuple[str, str], str]:
    formulas: dict[tuple[str, str], str] = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                value = cell.value
                if cell.data_type == "f" or _xlsx_is_formula_value(value):
                    if isinstance(value, ArrayFormula):
                        text = value.text or ""
                    elif isinstance(value, DataTableFormula):
                        text = str(value)
                    else:
                        text = str(value or "")
                    formulas[(ws.title, cell.coordinate)] = text
    return formulas


def _xlsx_cached_map(content: bytes) -> dict[tuple[str, str], Any]:
    wb = openpyxl.load_workbook(io.BytesIO(content), data_only=True, keep_links=True)
    cached: dict[tuple[str, str], Any] = {}
    formula_wb = openpyxl.load_workbook(
        io.BytesIO(content), data_only=False, keep_links=True, rich_text=True
    )
    formulas = _xlsx_formula_map(formula_wb)
    for sheet, coord in formulas:
        cached[(sheet, coord)] = wb[sheet][coord].value
    return cached


def _xlsx_defined_names(wb: openpyxl.Workbook) -> dict[str, str]:
    names: dict[str, str] = {}
    for name in wb.defined_names:
        defn = wb.defined_names[name]
        names[name] = getattr(defn, "attr_text", None) or getattr(defn, "value", "") or ""
    return names


def _xlsx_external_links(wb: openpyxl.Workbook) -> list[str]:
    links = []
    for link in getattr(wb, "_external_links", []) or []:
        file_link = getattr(link, "file_link", None)
        target = getattr(file_link, "Target", None) if file_link is not None else None
        links.append(str(target or link))
    return links


def _xlsx_normalize_range(value: str) -> str:
    text = str(value or "").replace("$", "").upper()
    if ":" not in text and text:
        return f"{text}:{text}"
    return text


def _xlsx_conditional_ranges(wb: openpyxl.Workbook) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for ws in wb.worksheets:
        ranges = []
        for cf_range in ws.conditional_formatting:
            ranges.append(_xlsx_normalize_range(str(getattr(cf_range, "sqref", cf_range))))
        result[ws.title] = tuple(sorted(ranges))
    return result


def _xlsx_validation_ranges(wb: openpyxl.Workbook) -> dict[str, tuple[str, ...]]:
    result: dict[str, tuple[str, ...]] = {}
    for ws in wb.worksheets:
        ranges = [_xlsx_normalize_range(str(dv.sqref)) for dv in ws.data_validations.dataValidation]
        result[ws.title] = tuple(sorted(ranges))
    return result


def _xlsx_merges(wb: openpyxl.Workbook) -> dict[str, tuple[str, ...]]:
    return {
        ws.title: tuple(sorted(str(item) for item in ws.merged_cells.ranges))
        for ws in wb.worksheets
    }


def _xlsx_snapshot_unconverted(
    wb: openpyxl.Workbook, converted_refs: set[tuple[str, str]]
) -> dict[tuple[str, str], tuple[Any, str, Optional[str], list[tuple[str, Optional[str], Any]]]]:
    snapshot = {}
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                ref = (ws.title, cell.coordinate)
                if ref in converted_refs:
                    continue
                snapshot[ref] = (
                    cell.value if not isinstance(cell.value, CellRichText) else str(cell.value),
                    cell.data_type,
                    _xlsx_cell_font_name(cell),
                    _xlsx_run_signature(cell.value),
                )
    return snapshot


def _xlsx_convert_cell(cell: Any) -> bool:
    value = cell.value
    if value is None or cell.data_type == "f" or _xlsx_is_formula_value(value):
        return False
    if not isinstance(value, (str, CellRichText)):
        return False
    cell_font = _xlsx_cell_font_name(cell)
    if isinstance(value, CellRichText):
        changed = False
        rebuilt: list[Any] = []
        for run in value:
            text = run.text if isinstance(run, TextBlock) else str(run)
            font_name = _xlsx_run_font_name(run, cell_font)
            decoded = _xlsx_decode_text(text, font_name)
            if decoded != text:
                changed = True
            if isinstance(run, TextBlock):
                rebuilt.append(TextBlock(copy(run.font), decoded))
            else:
                rebuilt.append(decoded)
        if not changed:
            return False
        cell.value = CellRichText(rebuilt)
        return True
    decoded = _xlsx_decode_text(value, cell_font)
    if decoded == value:
        return False
    cell.value = decoded
    return True


def _xlsx_features_preserved(original: bytes, rewritten: bytes) -> bool:
    if _xlsx_feature_relationships(original) != _xlsx_feature_relationships(rewritten):
        return False
    if _xlsx_feature_content_types(original) != _xlsx_feature_content_types(rewritten):
        return False
    if _xlsx_chart_payloads(original) != _xlsx_chart_payloads(rewritten):
        return False
    if _xlsx_part_names(original, "xl/externallinks/") != _xlsx_part_names(rewritten, "xl/externallinks/"):
        return False
    if _xlsx_part_names(original, "xl/charts/") != _xlsx_part_names(rewritten, "xl/charts/"):
        return False
    if _xlsx_part_names(original, "xl/drawings/") != _xlsx_part_names(rewritten, "xl/drawings/"):
        return False

    orig_wb = openpyxl.load_workbook(
        io.BytesIO(original), rich_text=True, keep_links=True, data_only=False
    )
    new_wb = openpyxl.load_workbook(
        io.BytesIO(rewritten), rich_text=True, keep_links=True, data_only=False
    )
    if orig_wb.sheetnames != new_wb.sheetnames:
        return False
    if _xlsx_merges(orig_wb) != _xlsx_merges(new_wb):
        return False
    if _xlsx_formula_map(orig_wb) != _xlsx_formula_map(new_wb):
        return False
    if _xlsx_defined_names(orig_wb) != _xlsx_defined_names(new_wb):
        return False
    if _xlsx_external_links(orig_wb) != _xlsx_external_links(new_wb):
        return False
    if _xlsx_conditional_ranges(orig_wb) != _xlsx_conditional_ranges(new_wb):
        return False
    if _xlsx_validation_ranges(orig_wb) != _xlsx_validation_ranges(new_wb):
        return False
    if [len(ws._charts) for ws in orig_wb.worksheets] != [len(ws._charts) for ws in new_wb.worksheets]:
        return False
    if _xlsx_cached_map(original) != _xlsx_cached_map(rewritten):
        return False
    return True


_SSML_NS = "http://schemas.openxmlformats.org/spreadsheetml/2006/main"
_REL_NS = "http://schemas.openxmlformats.org/officeDocument/2006/relationships"
_XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"


def _xlsx_skip(filename: str, content: bytes, reason: str) -> tuple[str, bytes]:
    logger.info("legacy_xlsx_normalize skipped original=%r reason=%s", filename, reason)
    return filename, content


def _xlsx_qn(tag: str) -> str:
    return f"{{{_SSML_NS}}}{tag}"


def _xlsx_register_namespaces(xml_bytes: bytes) -> None:
    for _event, (prefix, uri) in ET.iterparse(io.BytesIO(xml_bytes), events=("start-ns",)):
        ET.register_namespace(prefix, uri)


def _xlsx_serialize_xml(root: ET.Element, original: bytes) -> bytes:
    _xlsx_register_namespaces(original)
    payload = ET.tostring(root, encoding="utf-8", xml_declaration=True)
    original_decl = original.split(b"?>", 1)[0] if original.startswith(b"<?xml") else b""
    if b"standalone" in original_decl and b"standalone" not in payload.split(b"?>", 1)[0]:
        payload = payload.replace(b"?>", b' standalone="yes"?>', 1)
    return payload


def _xlsx_zip_name(archive: zipfile.ZipFile, wanted: str) -> Optional[str]:
    wanted_norm = wanted.replace("\\", "/").lower()
    for name in archive.namelist():
        if name.replace("\\", "/").lower() == wanted_norm:
            return name
    return None


def _xlsx_sheet_paths(archive: zipfile.ZipFile) -> dict[str, str]:
    workbook_name = _xlsx_zip_name(archive, "xl/workbook.xml")
    rels_name = _xlsx_zip_name(archive, "xl/_rels/workbook.xml.rels")
    if not workbook_name or not rels_name:
        raise ValueError("workbook relationships missing")
    rels_root = ET.fromstring(archive.read(rels_name))
    targets: dict[str, str] = {}
    for node in rels_root:
        if _xml_local(node.tag) != "relationship":
            continue
        rel_id = node.attrib.get("Id") or ""
        target = (node.attrib.get("Target") or "").replace("\\", "/")
        if not rel_id or not target:
            continue
        if target.startswith("/"):
            resolved = target.lstrip("/")
        else:
            resolved = posixpath.normpath(posixpath.join("xl", target)).replace("\\", "/")
        targets[rel_id] = resolved
    workbook_root = ET.fromstring(archive.read(workbook_name))
    paths: dict[str, str] = {}
    for node in workbook_root.iter():
        if _xml_local(node.tag) != "sheet":
            continue
        title = node.attrib.get("name") or ""
        rel_id = node.attrib.get(f"{{{_REL_NS}}}id") or node.attrib.get("id") or ""
        path = targets.get(rel_id)
        zip_name = _xlsx_zip_name(archive, path) if path else None
        if title and zip_name:
            paths[title] = zip_name
    if not paths:
        raise ValueError("worksheet paths missing")
    return paths


def _xlsx_cell_map(sheet_root: ET.Element) -> dict[str, ET.Element]:
    found: dict[str, ET.Element] = {}
    for node in sheet_root.iter():
        if _xml_local(node.tag) == "c" and node.attrib.get("r"):
            found[node.attrib["r"]] = node
    return found


def _xlsx_child(node: ET.Element, tag: str) -> Optional[ET.Element]:
    for child in node:
        if _xml_local(child.tag) == tag:
            return child
    return None


def _xlsx_text_nodes(container: ET.Element) -> list[ET.Element]:
    runs = [child for child in container if _xml_local(child.tag) == "r"]
    if runs:
        nodes = []
        for run in runs:
            text_node = _xlsx_child(run, "t")
            if text_node is None:
                raise ValueError("rich-text run missing text")
            nodes.append(text_node)
        return nodes
    text_node = _xlsx_child(container, "t")
    if text_node is None:
        raise ValueError("string container missing text")
    return [text_node]


def _xlsx_set_text_node(node: ET.Element, text: str) -> None:
    node.text = text
    if text[:1].isspace() or text[-1:].isspace():
        node.set(_XML_SPACE, "preserve")


def _xlsx_apply_converted_text(container: ET.Element, value: Any) -> None:
    nodes = _xlsx_text_nodes(container)
    if isinstance(value, CellRichText):
        texts = [run.text if isinstance(run, TextBlock) else str(run) for run in value]
    else:
        texts = ["" if value is None else str(value)]
    if len(nodes) != len(texts):
        raise ValueError("rich-text run count mismatch")
    for node, text in zip(nodes, texts):
        _xlsx_set_text_node(node, text or "")


def _xlsx_clone(node: ET.Element) -> ET.Element:
    return ET.fromstring(ET.tostring(node, encoding="utf-8"))


def _xlsx_rewrite_zip(content: bytes, replacements: dict[str, bytes]) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(content), "r") as zin, zipfile.ZipFile(out, "w") as zout:
        for info in zin.infolist():
            payload = replacements.get(info.filename, zin.read(info.filename))
            zout.writestr(info, payload)
    return out.getvalue()


def _xlsx_converted_payload(value: Any) -> tuple[Any, ...]:
    if isinstance(value, CellRichText):
        return ("rich", tuple(_xlsx_run_signature(value)))
    return ("plain", "" if value is None else str(value))


def _xlsx_patch_converted_text(content: bytes, wb: openpyxl.Workbook, converted_refs: set[tuple[str, str]]) -> bytes:
    with zipfile.ZipFile(io.BytesIO(content), "r") as archive:
        sheet_paths = _xlsx_sheet_paths(archive)
        replacements: dict[str, bytes] = {}
        sheet_roots: dict[str, ET.Element] = {}
        sheet_originals: dict[str, bytes] = {}
        sheet_cells: dict[str, dict[str, ET.Element]] = {}
        for title, zip_name in sheet_paths.items():
            original_xml = archive.read(zip_name)
            root = ET.fromstring(original_xml)
            sheet_roots[title] = root
            sheet_originals[title] = original_xml
            sheet_cells[title] = _xlsx_cell_map(root)

        sst_name = _xlsx_zip_name(archive, "xl/sharedStrings.xml")
        sst_original = archive.read(sst_name) if sst_name else None
        sst_root = ET.fromstring(sst_original) if sst_original is not None else None
        sst_items = [child for child in list(sst_root) if _xml_local(child.tag) == "si"] if sst_root is not None else []

        sst_users: dict[int, list[tuple[str, str]]] = {}
        for title, cells in sheet_cells.items():
            for coord, cell_node in cells.items():
                if (cell_node.attrib.get("t") or "") != "s":
                    continue
                value_node = _xlsx_child(cell_node, "v")
                if value_node is None or value_node.text is None:
                    continue
                sst_users.setdefault(int(value_node.text), []).append((title, coord))

        converted_by_sst: dict[int, list[tuple[str, str]]] = {}
        inline_converted: list[tuple[str, str]] = []
        for title, coord in converted_refs:
            cell_node = sheet_cells.get(title, {}).get(coord)
            if cell_node is None:
                raise ValueError(f"converted cell missing from sheet xml: {title}!{coord}")
            cell_type = cell_node.attrib.get("t") or ""
            if cell_type == "s":
                value_node = _xlsx_child(cell_node, "v")
                if value_node is None or value_node.text is None:
                    raise ValueError(f"shared-string index missing: {title}!{coord}")
                converted_by_sst.setdefault(int(value_node.text), []).append((title, coord))
            elif cell_type == "inlineStr":
                inline_converted.append((title, coord))
            else:
                raise ValueError(f"unsupported converted cell type {cell_type!r}: {title}!{coord}")

        sst_changed = False
        sheets_changed: set[str] = set()

        for sst_index, converted_cells in converted_by_sst.items():
            if sst_root is None or sst_index < 0 or sst_index >= len(sst_items):
                raise ValueError(f"shared string {sst_index} missing")
            users = sst_users.get(sst_index, [])
            payloads = {
                _xlsx_converted_payload(wb[title][coord].value) for title, coord in converted_cells
            }
            all_users_converted = len(users) == len(converted_cells) and set(users) == set(converted_cells)
            if all_users_converted and len(payloads) == 1:
                sample_title, sample_coord = converted_cells[0]
                _xlsx_apply_converted_text(sst_items[sst_index], wb[sample_title][sample_coord].value)
                sst_changed = True
                continue

            payload_to_index: dict[tuple[Any, ...], int] = {}
            for title, coord in converted_cells:
                payload = _xlsx_converted_payload(wb[title][coord].value)
                new_index = payload_to_index.get(payload)
                if new_index is None:
                    cloned = _xlsx_clone(sst_items[sst_index])
                    _xlsx_apply_converted_text(cloned, wb[title][coord].value)
                    sst_root.append(cloned)
                    sst_items.append(cloned)
                    new_index = len(sst_items) - 1
                    payload_to_index[payload] = new_index
                    sst_changed = True
                value_node = _xlsx_child(sheet_cells[title][coord], "v")
                if value_node is None:
                    raise ValueError(f"shared-string index missing: {title}!{coord}")
                value_node.text = str(new_index)
                sheets_changed.add(title)

        for title, coord in inline_converted:
            inline = _xlsx_child(sheet_cells[title][coord], "is")
            if inline is None:
                raise ValueError(f"inline string missing: {title}!{coord}")
            _xlsx_apply_converted_text(inline, wb[title][coord].value)
            sheets_changed.add(title)

        if sst_changed and sst_root is not None and sst_name and sst_original is not None:
            unique_count = len([child for child in sst_root if _xml_local(child.tag) == "si"])
            sst_root.set("uniqueCount", str(unique_count))
            replacements[sst_name] = _xlsx_serialize_xml(sst_root, sst_original)
        for title in sheets_changed:
            replacements[sheet_paths[title]] = _xlsx_serialize_xml(sheet_roots[title], sheet_originals[title])

    if not replacements:
        raise ValueError("no xlsx text parts were rewritten")
    return _xlsx_rewrite_zip(content, replacements), set(replacements)


def _xlsx_untouched_parts_match(original: bytes, rewritten: bytes, changed_names: set[str]) -> bool:
    with zipfile.ZipFile(io.BytesIO(original), "r") as orig, zipfile.ZipFile(io.BytesIO(rewritten), "r") as new:
        if set(orig.namelist()) != set(new.namelist()):
            return False
        changed = {name.replace("\\", "/").lower() for name in changed_names}
        for name in orig.namelist():
            if name.replace("\\", "/").lower() in changed:
                continue
            if orig.read(name) != new.read(name):
                return False
    return True


def _normalize_xlsx_upload(filename: str, content: bytes) -> tuple[str, bytes]:
    if not content:
        return filename, content
    unsafe = _xlsx_package_unsafe_reason(content)
    # Unreadable packages stay on today's later extract path.
    if unsafe == "not-zip" or unsafe == "missing-workbook":
        return _xlsx_skip(filename, content, unsafe)

    wb = openpyxl.load_workbook(
        io.BytesIO(content),
        rich_text=True,
        keep_links=True,
        data_only=False,
    )

    with zipfile.ZipFile(io.BytesIO(content)) as archive:
        package_rich = _xlsx_package_has_rich_text(archive)
    if package_rich and not _xlsx_loaded_has_rich_text(wb):
        return _xlsx_skip(filename, content, "rich-text-unreadable")

    converted_refs: set[tuple[str, str]] = set()
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                if _xlsx_convert_cell(cell):
                    converted_refs.add((ws.title, cell.coordinate))

    if not converted_refs:
        return filename, content

    unconverted = _xlsx_snapshot_unconverted(wb, converted_refs)
    expected_converted = {
        (ws.title, cell.coordinate): (
            _xlsx_plain_text(cell.value),
            _xlsx_run_signature(cell.value),
            isinstance(cell.value, CellRichText),
        )
        for ws in wb.worksheets
        for row in ws.iter_rows()
        for cell in row
        if (ws.title, cell.coordinate) in converted_refs
    }

    rewritten, changed_names = _xlsx_patch_converted_text(content, wb, converted_refs)
    if not _xlsx_untouched_parts_match(content, rewritten, changed_names):
        return _xlsx_skip(filename, content, "untouched-part-changed")
    if not _xlsx_features_preserved(content, rewritten):
        return _xlsx_skip(filename, content, "preservation-failed")

    check_wb = openpyxl.load_workbook(
        io.BytesIO(rewritten), rich_text=True, keep_links=True, data_only=False
    )
    for ref, (text, runs, was_rich) in expected_converted.items():
        cell = check_wb[ref[0]][ref[1]]
        if _xlsx_plain_text(cell.value) != text:
            return _xlsx_skip(filename, content, f"converted-mismatch:{ref[0]}!{ref[1]}")
        if was_rich and not isinstance(cell.value, CellRichText):
            return _xlsx_skip(filename, content, f"rich-text-lost:{ref[0]}!{ref[1]}")
        if was_rich and _xlsx_run_signature(cell.value) != runs:
            return _xlsx_skip(filename, content, f"rich-text-mismatch:{ref[0]}!{ref[1]}")
    for ref, expected in unconverted.items():
        cell = check_wb[ref[0]][ref[1]]
        got = (
            cell.value if not isinstance(cell.value, CellRichText) else str(cell.value),
            cell.data_type,
            _xlsx_cell_font_name(cell),
            _xlsx_run_signature(cell.value),
        )
        if got != expected:
            return _xlsx_skip(filename, content, f"unconverted-mismatch:{ref[0]}!{ref[1]}")

    logger.info(
        "legacy_xlsx_normalize original=%r sha256=%s converted=%d",
        filename,
        hashlib.sha256(content).hexdigest(),
        len(converted_refs),
    )
    return filename, rewritten


def normalize_excel_upload(filename: str, content: bytes) -> tuple[str, bytes]:
    """Convert legacy Kruti Dev / Chanakya Excel uploads to Unicode when safe.

    `.xls` keeps the existing BIFF conversion and error behavior.
    `.xlsx` is rewritten only when conversion and preservation both succeed.
    Other filenames, including CSV and PDF, return unchanged.

    Raises:
        LegacyXlsError: malformed, unsupported, or failed `.xls` conversion.
    """
    if _is_xls_filename(filename):
        if not content:
            raise LegacyXlsError("Uploaded .xls file is empty")
        return _convert_xls_bytes(content, filename)
    if _is_xlsx_filename(filename):
        try:
            return _normalize_xlsx_upload(filename, content)
        except Exception:
            logger.exception("legacy_xlsx_normalize failed for %r; returning original bytes", filename)
            return filename, content
    return filename, content
