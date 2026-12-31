"""Checks that do not need an expected ZIP.

* ``generic``: every case. A catalogue ZIP downloads, each workbook has one
  data sheet plus Metadata and NMDS, and no data sheet is empty.
* ``expect``: hand-written structure facts in case.yaml (table count, table
  shapes), taken from the input file by a person, never from app output.
* ``csv_fidelity``: every CSV cell reaches the catalogue unchanged.
* ``hindi_converted``: legacy-font Hindi became Unicode Devanagari; no
  Kruti Dev / Chanakya residue (Latin-1 letters) is left in text cells.
* ``hindi_glyphs``: no digit or Latin letter is glued inside a Hindi word
  (``सं2या`` is a missing glyph-map entry, not text).
* ``lgd_codes``: for an LGD village export, matched as one column with the
  Auto scope (which must find the export's state), every village name in the
  catalogue matches its own Village Code, auto-filled or (for repeated names)
  among the candidates offered for review.
"""
from __future__ import annotations

import csv
import re
from pathlib import Path

from tests.e2e.harness.workbooks import Book, cell_text, load_zip_workbooks
from tests.support.paths import BACKEND_DIR

DEVANAGARI = re.compile(r"[ऀ-ॿ]")
# Legacy Hindi fonts store glyphs as Latin-1 letters (e.g. "¼", "Ø", "ü").
LEGACY_RESIDUE = re.compile(r"[¡-¿À-ÿ]")
GLUED_GLYPH = re.compile(r"[ऀ-ॿ][0-9A-Za-z]|[0-9A-Za-z][ऀ-ॿ]")


def text_cells(books: list[Book]):
    for book in books:
        for row in book.ws.iter_rows(min_row=1, max_row=book.ws.max_row, max_col=book.source_max_col):
            for cell in row:
                value = cell_text(cell.value)
                if value:
                    yield book, cell.coordinate, value


# -- generic --------------------------------------------------------------
def check_generic(result) -> list[Book]:
    assert result.tables, "no tables extracted"
    assert result.zip_bytes, "no catalogue ZIP downloaded"
    books = load_zip_workbooks(result.zip_bytes)
    for book in books:
        assert book.wb.sheetnames[-2:] == ["Metadata", "NMDS"], (book.name, book.wb.sheetnames)
        assert any(any(v for v in row) for row in book.fingerprint), f"{book.name}: empty data sheet"
        assert book.metadata.get("title"), f"{book.name}: no title in Metadata"
    return books


# -- expect (hand-written structure) --------------------------------------
def table_shape(table: dict) -> tuple[int, int]:
    return len(table.get("rows") or []), len(table.get("columns") or [])


def check_expect(case, result) -> None:
    """Hand-written facts about the input. ``rows_contain`` needs the ZIP."""
    expect = case.expect
    tables = result.tables
    if "min_tables" in expect:
        assert len(tables) >= expect["min_tables"], (
            f"{len(tables)} tables extracted, expected at least {expect['min_tables']}"
        )
    if "tables" in expect:
        assert len(tables) == expect["tables"], (
            f"{len(tables)} tables extracted, expected {expect['tables']}: "
            f"{[(t.get('title'), table_shape(t)) for t in tables]}"
        )
    if "shapes" in expect:
        observed = sorted(table_shape(t) for t in tables)
        wanted = sorted(tuple(s) for s in expect["shapes"])
        assert observed == wanted, f"table (rows, columns) {observed}, expected {wanted}"


def check_rows_contain(case, books: list[Book]) -> None:
    """Each listed row must appear (as a row prefix) in some data sheet."""
    wanted = [[str(v) for v in row] for row in case.expect.get("rows_contain") or ()]
    grids = [list(row) for book in books for row in book.fingerprint]
    missing = [row for row in wanted if not any(list(g[: len(row)]) == row for g in grids)]
    if missing:
        first = missing[0][0]
        seen = [list(g) for g in grids if g and g[0] == first]
        raise AssertionError(f"rows missing from the catalogue: {missing}; rows starting {first!r}: {seen}")


# -- csv_fidelity ---------------------------------------------------------
def _norm(value: str) -> str:
    text = value.strip()
    try:
        number = float(text.replace(",", ""))
    except ValueError:
        return text
    return repr(int(number)) if number.is_integer() else repr(number)


def check_csv_fidelity(case, books: list[Book]) -> None:
    with case.input_path.open(encoding="utf-8-sig", newline="") as fh:
        source = [row for row in csv.reader(fh) if any(c.strip() for c in row)]
    header, body = source[0], source[1:]
    assert len(books) == 1, f"one CSV should give one workbook, got {len(books)}"
    grid = [list(row) for row in books[0].fingerprint]
    observed_header = grid[0]
    assert [h.strip() for h in header] == observed_header[: len(header)], (
        f"header changed: {observed_header} vs {header}"
    )
    observed_body = [row for row in grid[1:] if any(row)]
    assert len(observed_body) == len(body), f"{len(observed_body)} rows in catalogue, {len(body)} in CSV"
    for i, (want, got) in enumerate(zip(body, observed_body), start=2):
        want_n = [_norm(v) for v in want]
        got_n = [_norm(v) for v in got[: len(want)]]
        assert got_n == want_n, f"CSV line {i}: catalogue {got[: len(want)]} vs source {want}"


# -- hindi ----------------------------------------------------------------
def hindi_stats(books: list[Book]) -> dict:
    devanagari, residue, glued = [], [], []
    for book, where, value in text_cells(books):
        if DEVANAGARI.search(value):
            devanagari.append(value)
            if GLUED_GLYPH.search(value):
                glued.append(f"{book.title} {where}: {value}")
        elif LEGACY_RESIDUE.search(value):
            residue.append(f"{book.title} {where}: {value}")
    return {"devanagari": devanagari, "residue": residue, "glued": glued}


def check_hindi_converted(case, books: list[Book]) -> None:
    stats = hindi_stats(books)
    minimum = int(case.expect.get("devanagari_cells_min", 1))
    assert len(stats["devanagari"]) >= minimum, (
        f"{len(stats['devanagari'])} Devanagari cells in the catalogue, expected at least {minimum}"
    )
    assert not stats["residue"], f"legacy-font residue left unconverted: {stats['residue'][:10]}"


def check_hindi_glyphs(case, books: list[Book]) -> None:
    glued = hindi_stats(books)["glued"]
    assert not glued, f"digits/Latin glued inside Hindi words ({len(glued)}): {glued[:10]}"


# -- lgd_codes ------------------------------------------------------------
def check_lgd_codes(case, books: list[Book]) -> None:
    from app.services.classification.lgd_matching import match_lgd_column

    assert len(books) == 1, f"one LGD export should give one workbook, got {len(books)}"
    grid = [list(row) for row in books[0].fingerprint]
    header = [str(h or "").strip().casefold() for h in grid[0]]
    code_col = header.index("village code")
    name_col = header.index("village name (in english)")
    rows = [(str(r[name_col]).strip(), _norm(str(r[code_col]))) for r in grid[1:] if any(r)]
    # As Classify does: the whole column, with the Auto scope.
    result = match_lgd_column([name for name, _ in rows])
    assert result["scope"]["states"] == ["30"], result["scope"]
    matches = result["matches"]
    wrong = []
    for name, code in rows:
        m = matches.get(name) or {}
        offered = {_norm(str(c.get("code"))) for c in m.get("candidates") or []}
        ok = (m.get("auto_fill") and _norm(str(m.get("code"))) == code) or (
            m.get("ambiguous") and code in offered
        )
        if not ok:
            wrong.append((name, code, m.get("code"), m.get("kind")))
    assert not wrong, f"{len(wrong)} villages did not match their LGD code: {wrong[:10]}"


CHECKS = {
    "csv_fidelity": check_csv_fidelity,
    "lgd_codes": check_lgd_codes,
    "hindi_converted": check_hindi_converted,
    "hindi_glyphs": check_hindi_glyphs,
}


def observed_dir() -> Path:
    """Where observed catalogue ZIPs are written (gitignored; CI uploads it)."""
    import os

    root = os.environ.get("DHARA_E2E_OBSERVED_DIR") or str(
        BACKEND_DIR / ".e2e-observed"
    )
    path = Path(root)
    path.mkdir(parents=True, exist_ok=True)
    return path
