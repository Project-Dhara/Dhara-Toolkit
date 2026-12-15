"""CSV data ingestion: file → table grid candidates (no PyMuPDF, no LLM).

Primary path: layout-driven extractor (``layout_table_extractor``).
Legacy single-table CSV reader is retained as a fallback.
"""

from __future__ import annotations

import csv
import io
import logging
from pathlib import Path

from app.services.ingestion.utils.dataframe_build import dataframe_from_spreadsheet_rows
from app.services.ingestion.utils.grid import cell_str, context_text_from_grid
from app.services.ingestion.contracts import PagesGrouped, PreValidationInput, UnitContextText

logger = logging.getLogger(__name__)

INGEST_METHOD = "csv_grid"

# Layout joins multi-level header cells with this separator (Config.header_sep).
_LAYOUT_HEADER_SEP = " | "
# Reject layout only when both signals fire (conservative; default stays layout).
# Any body-row loss plus heavily piped names; healthy CSVs keep ratio == 1.0.
_MISPARSE_MIN_PIPED_SEPS = 3


def _decode_csv_text(content: bytes) -> str | None:
    for enc in ("utf-8-sig", "utf-8", "latin-1"):
        try:
            return content.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def _count_nonblank_csv_rows(content: bytes) -> int:
    """Count non-blank rows in raw CSV bytes (same decode order as legacy)."""
    text = _decode_csv_text(content)
    if text is None:
        return 0
    return sum(1 for r in csv.reader(io.StringIO(text)) if any(cell_str(c) for c in r))


def _layout_csv_looks_misparsed(pre: PreValidationInput, content: bytes) -> bool:
    """True when layout clearly ate flat CSV body rows into piped headers.

    Requires both row loss and piped column names so healthy report CSVs keep
    the layout path.
    """
    pages = pre.get("pages_grouped") or {}
    layout_rows = 0
    max_piped_seps = 0
    for cands in pages.values():
        for cand in cands or []:
            df = cand.get("df")
            if df is None:
                continue
            try:
                layout_rows += int(len(df))
            except Exception:
                continue
            cols = getattr(df, "columns", None)
            if cols is None:
                continue
            for col in cols:
                max_piped_seps = max(max_piped_seps, str(col).count(_LAYOUT_HEADER_SEP))

    raw_rows = _count_nonblank_csv_rows(content)
    expected_body = max(0, raw_rows - 1)
    if expected_body <= 0:
        return False
    # Flat eval CSVs can lose only a small fraction (e.g. ~7%) while still
    # mangling headers; require any shortfall plus piped names.
    row_loss = layout_rows < expected_body
    piped_headers = max_piped_seps >= _MISPARSE_MIN_PIPED_SEPS
    return bool(row_loss and piped_headers)


def _legacy_ingest_bytes(content: bytes, filename: str = "") -> PreValidationInput:
    text = _decode_csv_text(content)
    if text is None:
        raise ValueError("Could not decode CSV (expected utf-8 or latin-1)")

    reader = csv.reader(io.StringIO(text))
    rows = [list(r) for r in reader if any(cell_str(c) for c in r)]
    pages_grouped: PagesGrouped = {}
    unit_context: UnitContextText = {}
    if not rows:
        return PreValidationInput(
            pages_grouped=pages_grouped,
            unit_context=unit_context,
            source_type="csv",
            source_file=filename,
        )

    # Spreadsheet header detect — not PDF dataframe_from_extracted_rows.
    df = dataframe_from_spreadsheet_rows(rows)
    if df is None or getattr(df, "empty", True):
        return PreValidationInput(
            pages_grouped=pages_grouped,
            unit_context=unit_context,
            source_type="csv",
            source_file=filename,
        )

    unit = 1
    pages_grouped[unit] = [
        {
            "page": unit,
            "method": INGEST_METHOD,
            "df": df,
            "bbox": None,
            "sheet": Path(filename).stem or "csv",
            "source_file": filename,
        }
    ]
    unit_context[unit] = context_text_from_grid(rows, sheet_name="csv", filename=filename)
    return PreValidationInput(
        pages_grouped=pages_grouped,
        unit_context=unit_context,
        source_type="csv",
        source_file=filename,
    )


def ingest_bytes(content: bytes, filename: str = "") -> PreValidationInput:
    from app.services.ingestion.layout_ingest import ingest_with_layout_extractor

    try:
        pre = ingest_with_layout_extractor(
            source_type="csv",
            filename=filename or "upload.csv",
            content=content,
        )
        if pre.get("pages_grouped"):
            if _layout_csv_looks_misparsed(pre, content):
                logger.info(
                    "layout CSV looks misparsed for %s; using legacy ingest",
                    filename or "upload.csv",
                )
                return _legacy_ingest_bytes(content, filename)
            return pre
        logger.info(
            "layout extractor found no CSV tables for %s; trying legacy ingest",
            filename or "upload.csv",
        )
    except Exception:
        logger.exception(
            "layout CSV ingest failed for %s; falling back to legacy",
            filename or "upload.csv",
        )
    return _legacy_ingest_bytes(content, filename)


def ingest_path(path: Path) -> PreValidationInput:
    from app.services.ingestion.layout_ingest import ingest_with_layout_extractor

    path = Path(path)
    content = path.read_bytes()
    try:
        pre = ingest_with_layout_extractor(
            source_type="csv",
            filename=path.name,
            path=path,
        )
        if pre.get("pages_grouped"):
            if _layout_csv_looks_misparsed(pre, content):
                logger.info(
                    "layout CSV looks misparsed for %s; using legacy ingest",
                    path.name,
                )
                return _legacy_ingest_bytes(content, path.name)
            return pre
        logger.info(
            "layout extractor found no CSV tables for %s; trying legacy ingest",
            path.name,
        )
    except Exception:
        logger.exception(
            "layout CSV ingest failed for %s; falling back to legacy",
            path.name,
        )
    return _legacy_ingest_bytes(content, path.name)
