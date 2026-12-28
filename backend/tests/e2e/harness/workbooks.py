"""Read catalogue ZIPs and compare them by workbook content.

Dataset ids, ZIP entry names, the export month and model-written metadata
sentences differ between runs, so they are not compared. Code/Definition
columns that Classify appends are not compared here either: classification is
graded by the NIC tests and the NIC eval set, not by these snapshots.
"""
from __future__ import annotations

import io
import re
import zipfile
from dataclasses import dataclass

from openpyxl import load_workbook

# Fields an LLM writes; they are skipped when comparing metadata.
LLM_META_FIELDS = frozenset({"description", "key_statistics", "remarks", "geography"})
VOLATILE_META_FIELDS = frozenset({"last_updated"})
# Dataset ids come from a database sequence and the org's id config.
DATASET_ID = re.compile(r"\bDDI_[A-Z0-9]+(?:_[A-Z0-9]+)*_\d{3,}\b")


def mask_ids(value: str) -> str:
    return DATASET_ID.sub("<dataset-id>", value or "")
ENRICH_HEADERS = {
    "lgd codes", "lgd definition", "nco 2015 codes", "nco definition",
    "nic 2008 codes", "nic 2025 codes", "nic 2008 definition", "nic 2025 definition",
    "nic definition", "code", "definition",
}


def cell_text(value) -> str:
    return "" if value is None else str(value).strip()


def is_enrich_header(name: str) -> bool:
    folded = name.casefold()
    return bool(folded) and (
        folded in ENRICH_HEADERS
        or folded.startswith("code (")
        or folded.startswith("definition (")
        or (folded.startswith("nic ") and ("code" in folded or "definition" in folded))
        or (folded.startswith("lgd ") and ("code" in folded or "definition" in folded))
        or (folded.startswith("nco ") and ("code" in folded or "definition" in folded))
    )


def data_sheet(wb):
    sheets = [ws for ws in wb.worksheets if ws.title.casefold() not in {"metadata", "nmds"}]
    assert len(sheets) == 1, [ws.title for ws in wb.worksheets]
    return sheets[0]


def source_max_col(ws) -> int:
    """Last source column before Code/Definition enrichment columns.

    CSV catalogues use a single header row, so row 2 is data; a data value of
    ``code`` must not end the source block. Two-row Excel headers still count
    row 2 when row 1 is blank above it.
    """
    last = ws.max_column or 1
    for col in range(1, last + 1):
        top = cell_text(ws.cell(1, col).value)
        leaf = cell_text(ws.cell(2, col).value)
        if is_enrich_header(top) or (not top and is_enrich_header(leaf)):
            return max(1, col - 1)
    return last


def sheet_grid(ws, max_col: int) -> list[list[tuple]]:
    return [
        [(c.value, c.data_type) for c in row]
        for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=max_col)
    ]


def merges(ws, max_col: int) -> set[str]:
    return {str(r) for r in ws.merged_cells.ranges if r.max_col <= max_col}


def metadata_map(wb) -> dict[str, str]:
    if "Metadata" not in wb.sheetnames:
        return {}
    out = {}
    for row in wb["Metadata"].iter_rows(min_row=2, max_col=2, values_only=True):
        if row[0]:
            out[str(row[0])] = cell_text(row[1])
    return out


@dataclass
class Book:
    name: str
    wb: object
    ws: object
    source_max_col: int
    metadata: dict
    fingerprint: tuple

    @property
    def title(self) -> str:
        return self.metadata.get("title") or self.ws.title


def load_zip_workbooks(payload: bytes) -> list[Book]:
    books = []
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        for name in sorted(zf.namelist()):
            if not name.lower().endswith(".xlsx"):
                continue
            wb = load_workbook(io.BytesIO(zf.read(name)), data_only=False)
            ws = data_sheet(wb)
            max_col = source_max_col(ws)
            fingerprint = tuple(
                tuple(cell_text(v) for v in row)
                for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=max_col, values_only=True)
            )
            books.append(Book(name, wb, ws, max_col, metadata_map(wb), fingerprint))
    assert books, "catalogue ZIP has no .xlsx workbooks"
    return books


def _first_difference(exp: Book, obs: Book) -> str:
    rows = max(len(exp.fingerprint), len(obs.fingerprint))
    for r in range(rows):
        e = exp.fingerprint[r] if r < len(exp.fingerprint) else ()
        o = obs.fingerprint[r] if r < len(obs.fingerprint) else ()
        if e != o:
            return f"row {r + 1}: expected {list(e)} observed {list(o)}"
    return "same cell text; types or merges differ"


def _closest(exp: Book, candidates: list[Book]) -> Book | None:
    def score(obs: Book) -> int:
        return sum(1 for a, b in zip(exp.fingerprint, obs.fingerprint) if a == b)
    return max(candidates, key=score) if candidates else None


def _compared_metadata(book: Book) -> tuple:
    """Metadata the comparison checks, with ids masked (same rule as below)."""
    skip = LLM_META_FIELDS | VOLATILE_META_FIELDS
    return tuple(sorted((k, mask_ids(v)) for k, v in book.metadata.items() if k not in skip))


def pair_books(expected: list[Book], observed: list[Book]) -> list[tuple[Book, Book]]:
    """Pair workbooks by source-column content (order and names vary).

    Several workbooks can hold identical data sheets (e.g. the same header
    block split off three different tables), and the ZIP order changes from
    run to run. Among identical sheets, prefer the one whose metadata also
    matches, so the pairing does not depend on that order.
    """
    unused = list(observed)
    pairs, problems = [], []
    for exp in expected:
        same_data = [obs for obs in unused if obs.fingerprint == exp.fingerprint]
        want = _compared_metadata(exp)
        match = next((obs for obs in same_data if _compared_metadata(obs) == want), None)
        if match is None and same_data:
            match = same_data[0]
        if match is None:
            near = _closest(exp, unused)
            detail = f"; closest observed {near.name}: {_first_difference(exp, near)}" if near else ""
            problems.append(f"no observed workbook matches expected {exp.name} ({exp.title!r}){detail}")
            continue
        unused.remove(match)
        pairs.append((exp, match))
    for obs in unused:
        problems.append(f"unexpected observed workbook {obs.name} ({obs.title!r})")
    assert not problems, "\n".join(problems)
    return pairs


def assert_catalogue_matches(
    expected_payload: bytes, observed_payload: bytes, *, compare_metadata: bool = True
) -> None:
    expected = load_zip_workbooks(expected_payload)
    observed = load_zip_workbooks(observed_payload)
    assert len(observed) == len(expected), (
        f"{len(observed)} workbooks observed, {len(expected)} expected"
    )
    for exp, obs in pair_books(expected, observed):
        where = f"{exp.name} ({exp.title!r})"
        assert obs.wb.sheetnames[-2:] == ["Metadata", "NMDS"], (where, obs.wb.sheetnames)
        assert sheet_grid(obs.ws, exp.source_max_col) == sheet_grid(exp.ws, exp.source_max_col), (
            f"{where}: cell values or types differ"
        )
        assert merges(obs.ws, exp.source_max_col) == merges(exp.ws, exp.source_max_col), (
            f"{where}: merged cells differ"
        )
        if not compare_metadata:
            continue
        assert list(obs.metadata) == list(exp.metadata), f"{where}: metadata fields differ"
        skip = LLM_META_FIELDS | VOLATILE_META_FIELDS
        diffs = {
            k: (obs.metadata.get(k), v)
            for k, v in exp.metadata.items()
            if k not in skip and mask_ids(obs.metadata.get(k)) != mask_ids(v)
        }
        assert not diffs, f"{where}: metadata values differ (observed, expected): {diffs}"
