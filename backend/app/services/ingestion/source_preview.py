"""Original-sheet preview for Excel / CSV review tables.

Preview compares an extracted table against its source. PDFs use a rendered
page crop; spreadsheets have no page image, so this returns the cells of the
original sheet region (display text + merges) for the frontend to draw.

The review table only keeps ``sheet`` and ``page`` (the extraction unit
number assigned in ``layout_ingest.tables_to_pre_validation``). The stored
upload bytes are re-read with the same layout extractor so ``page`` maps back
to the exact cell range. When that mapping is unavailable (legacy-ingest jobs,
sheet renamed, etc.) the whole used range of the sheet is returned instead.
"""
from __future__ import annotations

import logging
import re
import tempfile
import threading
from collections import OrderedDict
from datetime import date, datetime, time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

logger = logging.getLogger(__name__)

MAX_PREVIEW_ROWS = 400
MAX_PREVIEW_COLS = 60

_CSV_SUFFIXES = {".csv", ".tsv", ".txt"}
_RANGE_RE = re.compile(r"^([A-Z]+)(\d+):([A-Z]+)(\d+)$")

# Re-extraction is the expensive step; keep a few workbooks' layouts warm so
# flipping between tables of one upload does not re-parse the file each time.
_CACHE_MAX = 8
_cache: "OrderedDict[str, List[Dict[str, Any]]]" = OrderedDict()
_cache_lock = threading.Lock()


def _col_index(letters: str) -> int:
    n = 0
    for ch in letters:
        n = n * 26 + (ord(ch) - 64)
    return n - 1


def _col_letter(idx: int) -> str:
    out = ""
    n = idx + 1
    while n:
        n, rem = divmod(n - 1, 26)
        out = chr(65 + rem) + out
    return out


def parse_cell_range(ref: str) -> Optional[Tuple[int, int, int, int]]:
    """``"A5:H40"`` → zero-based inclusive ``(r0, c0, r1, c1)``."""
    m = _RANGE_RE.match(str(ref or "").strip().upper())
    if not m:
        return None
    c0, r0, c1, r1 = _col_index(m.group(1)), int(m.group(2)) - 1, _col_index(m.group(3)), int(m.group(4)) - 1
    return min(r0, r1), min(c0, c1), max(r0, r1), max(c0, c1)


def _suffix_for(content: bytes, filename: str, source_type: str) -> str:
    # .xls uploads are converted to .xlsx before storage, so sniff the zip header.
    if content[:2] == b"PK":
        return ".xlsx"
    suffix = Path(filename or "").suffix.lower()
    if suffix in _CSV_SUFFIXES:
        return suffix
    return ".csv" if source_type == "csv" else ".xlsx"


def _cell_text(grid: Any, r: int, c: int) -> str:
    shown = grid.shown.get((r, c))
    if shown is not None:
        return str(shown)
    v = grid.val[r][c]
    if v is None:
        return ""
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, float) and v.is_integer() and abs(v) < 1e15:
        return str(int(v))
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d %H:%M:%S") if (v.hour or v.minute or v.second) else v.strftime("%Y-%m-%d")
    if isinstance(v, (date, time)):
        return v.isoformat()
    return str(v)


def _load_layout(content: bytes, filename: str, source_type: str) -> List[Dict[str, Any]]:
    """Per sheet: grid + unit→cell_range, numbered exactly like ingest does."""
    from app.services.ingestion.layout_ingest import _DEFAULT_CFG, _candidate_dataframe
    from app.services.ingestion.layout_table_extractor import (
        extract_grid,
        load_csv_grid,
        load_excel_grids,
    )

    suffix = _suffix_for(content, filename, source_type)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(suffix=suffix, delete=False) as tmp:
            tmp.write(content)
            tmp_path = Path(tmp.name)
        if suffix in _CSV_SUFFIXES:
            stem = Path(filename).stem if filename else "csv"
            grids = [(stem, load_csv_grid(tmp_path, _DEFAULT_CFG))]
        else:
            grids = [(sheet, grid) for sheet, grid, _notes in load_excel_grids(tmp_path, _DEFAULT_CFG)]

        sheets: List[Dict[str, Any]] = []
        unit = 0
        for sheet, grid in grids:
            ranges: Dict[int, str] = {}
            try:
                tables = extract_grid(grid, filename, sheet, _DEFAULT_CFG)
            except Exception:
                logger.exception("source preview: layout extract failed for sheet %s", sheet)
                tables = []
            for table in tables:
                # Ingest skips tables without a usable frame; mirror that so
                # unit numbers line up with the review table's ``page``.
                if _candidate_dataframe(table) is None:
                    continue
                unit += 1
                ranges[unit] = table.cell_range
            sheets.append({"sheet": sheet, "grid": grid, "ranges": ranges})
        return sheets
    finally:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except Exception:
                pass


def _cached_layout(cache_key: str, content: bytes, filename: str, source_type: str) -> List[Dict[str, Any]]:
    with _cache_lock:
        hit = _cache.get(cache_key)
        if hit is not None:
            _cache.move_to_end(cache_key)
            return hit
    sheets = _load_layout(content, filename, source_type)
    with _cache_lock:
        _cache[cache_key] = sheets
        _cache.move_to_end(cache_key)
        while len(_cache) > _CACHE_MAX:
            _cache.popitem(last=False)
    return sheets


def _region_payload(grid: Any, r0: int, c0: int, r1: int, c1: int) -> Dict[str, Any]:
    r1_cap = min(r1, r0 + MAX_PREVIEW_ROWS - 1)
    c1_cap = min(c1, c0 + MAX_PREVIEW_COLS - 1)
    rows = [[_cell_text(grid, r, c) for c in range(c0, c1_cap + 1)] for r in range(r0, r1_cap + 1)]
    merges = []
    for mr0, mc0, mr1, mc1 in grid.merges:
        if mr1 < r0 or mr0 > r1_cap or mc1 < c0 or mc0 > c1_cap:
            continue
        a0, b0 = max(mr0, r0), max(mc0, c0)
        a1, b1 = min(mr1, r1_cap), min(mc1, c1_cap)
        if a1 == a0 and b1 == b0:
            continue
        merges.append([a0 - r0, b0 - c0, a1 - r0, b1 - c0])
    return {
        "cell_range": f"{_col_letter(c0)}{r0 + 1}:{_col_letter(c1)}{r1 + 1}",
        "row_numbers": list(range(r0 + 1, r1_cap + 2)),
        "col_letters": [_col_letter(c) for c in range(c0, c1_cap + 1)],
        "rows": rows,
        "merges": merges,
        "truncated": r1_cap < r1 or c1_cap < c1,
    }


def build_source_preview(
    content: bytes,
    *,
    filename: str,
    source_type: str,
    sheet: Optional[str],
    unit: Optional[int],
    cache_key: str,
) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Return ``(payload, error)`` for the original sheet region of one table."""
    if not content:
        return None, "Source file is no longer available (re-upload to enable comparison)."
    try:
        sheets = _cached_layout(cache_key, content, filename, source_type)
    except Exception as e:
        logger.exception("source preview: could not read %s", filename)
        return None, f"Could not read source file: {e}"
    if not sheets:
        return None, "Source file has no readable sheets."

    want = str(sheet or "").strip()
    by_name = next((s for s in sheets if s["sheet"] == want), None) if want else None
    # Single-sheet files (CSV, or a renamed lone sheet) still have one obvious source.
    if by_name is None and len(sheets) == 1:
        by_name = sheets[0]

    target = by_name
    cell_range = None
    if unit is not None:
        for s in ([by_name] if by_name else sheets):
            if unit in s["ranges"]:
                target, cell_range = s, s["ranges"][unit]
                break
    if target is None:
        return None, f"Sheet '{want}' was not found in the source file."

    grid = target["grid"]
    if not grid.n_rows or not grid.n_cols:
        return None, f"Sheet '{target['sheet']}' is empty in the source file."

    bounds = parse_cell_range(cell_range) if cell_range else None
    context_rows = 0
    if bounds:
        r0, c0, r1, c1 = bounds
        r1, c1 = min(r1, grid.n_rows - 1), min(c1, grid.n_cols - 1)
        top = _caption_start_row(grid, target["ranges"].values(), r0, c0, c1)
        context_rows = r0 - top
        r0 = top
        scope = "table"
    else:
        r0, c0, r1, c1 = 0, 0, grid.n_rows - 1, grid.n_cols - 1
        scope = "sheet"

    payload = _region_payload(grid, r0, c0, r1, c1)
    payload.update({
        "sheet": target["sheet"],
        "scope": scope,
        "source_type": source_type,
        "context_rows": context_rows,
    })
    return payload, None


_CAPTION_LOOKBACK = 4


def _caption_start_row(grid: Any, ranges: Any, r0: int, c0: int, c1: int) -> int:
    """Pull title/caption rows sitting just above a table into the preview.

    The extractor's range starts at the header; banners like "Table 1: …"
    above it are part of what the steward sees in the file. Never reach into
    another table's range, and drop leading blank rows.
    """
    floor = max(0, r0 - _CAPTION_LOOKBACK)
    for ref in ranges:
        b = parse_cell_range(ref)
        if not b or b[0] >= r0:
            continue
        if b[3] < c0 or b[1] > c1:
            continue
        floor = max(floor, b[2] + 1)

    def has_text(r: int) -> bool:
        return any(grid.val[r][c] is not None for c in range(c0, min(c1, grid.n_cols - 1) + 1))

    top = r0
    for r in range(r0 - 1, floor - 1, -1):
        if has_text(r):
            top = r
    return top
