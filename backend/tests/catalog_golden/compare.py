"""Compare catalogue ZIPs by workbook content, not dataset ids or entry names."""
from __future__ import annotations

import io
import zipfile
from datetime import date

from openpyxl import load_workbook

LLM_META_FIELDS = ("description", "key_statistics", "remarks", "geography")
ENRICH_HEADERS = {
    "lgd codes", "lgd definition", "nco 2015 codes", "nco definition",
    "nic 2008 codes", "nic 2025 codes", "nic definition", "code", "definition",
}


def cell_text(value) -> str:
    return "" if value is None else str(value).strip()


def data_sheet(wb):
    skip = {"metadata", "nmds"}
    sheets = [ws for ws in wb.worksheets if ws.title.casefold() not in skip]
    assert len(sheets) == 1, [ws.title for ws in wb.worksheets]
    return sheets[0]


def header_name(ws, col: int) -> str:
    top = cell_text(ws.cell(1, col).value)
    leaf = cell_text(ws.cell(2, col).value)
    return leaf or top


def _is_enrich_header(name: str) -> bool:
    folded = name.casefold()
    return bool(folded) and (
        folded in ENRICH_HEADERS
        or folded.startswith("code (")
        or folded.startswith("definition (")
        or (folded.startswith("nic ") and "code" in folded)
        or (folded.startswith("nic ") and "definition" in folded)
    )


def source_max_col(ws) -> int:
    """Last source column before Code/Definition enrichment.

    CSV catalogues use a single header row, so row 2 is data and must not
    be treated as a leaf header (a data value of ``code`` is common).
    Two-row Excel headers still count row 2 when row 1 is blank.
    """
    last = ws.max_column or 1
    for col in range(1, last + 1):
        top = cell_text(ws.cell(1, col).value)
        leaf = cell_text(ws.cell(2, col).value)
        if _is_enrich_header(top) or (not top and _is_enrich_header(leaf)):
            return max(1, col - 1)
    return last


def sheet_grid(ws, max_col: int) -> list[list[tuple]]:
    grid = []
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=max_col):
        grid.append([(c.value, c.data_type) for c in row])
    return grid


def merges(ws, max_col: int) -> set[str]:
    out = set()
    for rng in ws.merged_cells.ranges:
        if rng.min_col > max_col:
            continue
        if rng.max_col > max_col:
            continue
        out.add(str(rng))
    return out


def metadata_map(wb) -> dict[str, str]:
    if "Metadata" not in wb.sheetnames:
        return {}
    out = {}
    for row in wb["Metadata"].iter_rows(min_row=2, max_col=2, values_only=True):
        if row[0]:
            out[str(row[0])] = cell_text(row[1])
    return out


def fingerprint(ws) -> tuple:
    max_col = source_max_col(ws)
    values = []
    for row in ws.iter_rows(min_row=1, max_row=ws.max_row, max_col=max_col, values_only=True):
        values.append(tuple(cell_text(v) for v in row))
    return tuple(values)


def load_zip_workbooks(payload: bytes) -> list[dict]:
    out = []
    with zipfile.ZipFile(io.BytesIO(payload)) as zf:
        for name in zf.namelist():
            if not name.lower().endswith(".xlsx"):
                continue
            wb = load_workbook(io.BytesIO(zf.read(name)), data_only=False)
            ws = data_sheet(wb)
            out.append({
                "name": name,
                "wb": wb,
                "ws": ws,
                "fingerprint": fingerprint(ws),
                "source_max_col": source_max_col(ws),
                "metadata": metadata_map(wb),
            })
    assert out, "catalogue ZIP has no .xlsx workbooks"
    return out


def enrich_map(ws) -> dict[str, dict[str, tuple[str, str]]]:
    """label column values → (code, definition) for each enrichment pair."""
    max_col = ws.max_column or 1
    source_max = source_max_col(ws)
    pairs = []
    col = source_max + 1
    while col + 1 <= max_col:
        pairs.append((col, col + 1))
        col += 2
    label_col = 2 if source_max >= 2 else 1
    maps = {}
    for code_col, def_col in pairs:
        header = cell_text(ws.cell(1, code_col).value) or header_name(ws, code_col)
        mapping = {}
        for r in range(3, ws.max_row + 1):
            label = cell_text(ws.cell(r, label_col).value)
            if not label:
                continue
            mapping[label] = (
                cell_text(ws.cell(r, code_col).value) or "-",
                cell_text(ws.cell(r, def_col).value) or "-",
            )
        maps[header.casefold()] = mapping
    return maps


def golden_has_classification(expected_books: list[dict], header: str) -> bool:
    return any(header in enrich_map(b["ws"]) for b in expected_books)


def _nic_code_header(name: str) -> bool:
    folded = name.casefold()
    return folded.startswith("nic ") and "code" in folded


def golden_has_nic(expected_books: list[dict]) -> bool:
    return any(_nic_code_header(header) for book in expected_books for header in enrich_map(book["ws"]))


def _enrich_pairs(ws) -> list[tuple[int, int]]:
    source_max = source_max_col(ws)
    pairs = []
    col = source_max + 1
    max_col = ws.max_column or 1
    while col + 1 <= max_col:
        pairs.append((col, col + 1))
        col += 2
    return pairs


def _header_key(name: str) -> str:
    return "".join(ch for ch in str(name or "").casefold() if ch.isalnum())


def _source_col_named(ws, column_name: str) -> int | None:
    want = _header_key(column_name)
    if not want:
        return None
    for col in range(1, source_max_col(ws) + 1):
        if _header_key(cell_text(ws.cell(1, col).value)) == want:
            return col
    return None


def _data_start_row(ws) -> int:
    """Excel vital-stats sheets keep a second header row; CSV starts data on row 2."""
    source_max = source_max_col(ws)
    # Two-row headers usually leave some row-1 group cells blank.
    blanks = sum(1 for col in range(1, source_max + 1) if not cell_text(ws.cell(1, col).value))
    return 3 if blanks else 2


def _label_def_hits(ws, label_col: int, def_col: int, start: int) -> int:
    hits = 0
    for r in range(start, ws.max_row + 1):
        label = cell_text(ws.cell(r, label_col).value).casefold()
        defin = cell_text(ws.cell(r, def_col).value).casefold()
        if label and defin and (label == defin or label in defin or defin in label):
            hits += 1
    return hits


def _mapping_from_col(ws, label_col: int, code_col: int, def_col: int, start: int) -> dict:
    mapping = {}
    for r in range(start, ws.max_row + 1):
        label = cell_text(ws.cell(r, label_col).value)
        if not label:
            continue
        mapping[label] = (
            cell_text(ws.cell(r, code_col).value) or "-",
            cell_text(ws.cell(r, def_col).value) or "-",
        )
    return mapping


def nic_codes_for_values(expected_books: list[dict], values: list[str], column_name: str = "") -> dict:
    """Map a Classify column's labels to golden NIC codes.

    Each NIC pair is owned by the source column whose labels best match that
    pair's definitions. LGD/NCO goldens keep ``enrich_map`` unless a column
    name is supplied.
    """
    want = {v for v in values if v}
    best = {}
    best_score = -1
    for book in expected_books:
        ws = book["ws"]
        start = _data_start_row(ws)
        named = _source_col_named(ws, column_name) if column_name else None
        nic_pairs = [
            (code_col, def_col)
            for code_col, def_col in _enrich_pairs(ws)
            if _nic_code_header(cell_text(ws.cell(1, code_col).value))
        ]
        label_cols = [named] if named else list(range(1, book["source_max_col"] + 1))
        for label_col in label_cols:
            for code_col, def_col in nic_pairs:
                mapping = _mapping_from_col(ws, label_col, code_col, def_col, start)
                hit = len(want & set(mapping))
                sim = _label_def_hits(ws, label_col, def_col, start)
                score = sim * 1000 + hit
                if score > best_score:
                    best_score = score
                    best = mapping
    return best


def codes_for_column(expected_books: list[dict], values: list[str], kind: str, column_name: str) -> dict:
    """Golden codes for one Classify column, keyed by that column's labels."""
    if kind == "nic":
        return nic_codes_for_values(expected_books, values, column_name)
    want_header = "lgd codes" if kind == "lgd" else "nco 2015 codes"
    best = {}
    best_hit = -1
    want = {v for v in values if v}
    for book in expected_books:
        ws = book["ws"]
        start = _data_start_row(ws)
        named = _source_col_named(ws, column_name)
        pair = next(
            (
                (code_col, def_col)
                for code_col, def_col in _enrich_pairs(ws)
                if (cell_text(ws.cell(1, code_col).value).casefold() == want_header)
            ),
            None,
        )
        if named and pair:
            mapping = _mapping_from_col(ws, named, pair[0], pair[1], start)
        else:
            mapping = enrich_map(ws).get(want_header) or {}
        hit = len(want & set(mapping))
        if hit > best_hit:
            best_hit = hit
            best = mapping
    return best


def codes_for_save(column_rows: list[dict], matches: dict, golden: dict) -> list[dict]:
    saved = []
    for row in column_rows:
        value = cell_text(row.get("value") or row.get("code"))
        out = {
            "value": value,
            "code": cell_text(row.get("code")),
            "definition": cell_text(row.get("definition")),
        }
        want = golden.get(value)
        match = matches.get(value) if value else None
        if want and want[0] and want[0] != "-":
            out["code"], out["definition"] = want
        elif match and match.get("auto_fill"):
            code = str(match.get("code") or match.get("lgd_code") or "").strip()
            if code:
                out["code"] = code
                title = match.get("title") or match.get("name_english") or match.get("definition")
                out["definition"] = cell_text(title) or "-"
            else:
                out["code"] = "-"
                out["definition"] = "-"
        elif want:
            out["code"], out["definition"] = want
        elif not match:
            out["code"] = "-"
            out["definition"] = "-"
        saved.append(out)
    return saved


def golden_codes_for_values(
    expected_books: list[dict], values: list[str], kind: str, column_name: str = ""
) -> dict:
    if column_name:
        return codes_for_column(expected_books, values, kind, column_name)
    if kind == "nic":
        return nic_codes_for_values(expected_books, values)
    want = {v for v in values if v}
    kind_key = "lgd codes" if kind == "lgd" else "nco 2015 codes"
    best = {}
    best_hit = -1
    for book in expected_books:
        maps = enrich_map(book["ws"])
        mapping = maps.get(kind_key) or {}
        hit = len(want & set(mapping))
        if hit > best_hit:
            best_hit = hit
            best = mapping
    return best


def pair_books(expected_books: list[dict], observed_books: list[dict]) -> list[tuple[dict, dict]]:
    unused = list(observed_books)
    pairs = []
    for exp in expected_books:
        match = next((obs for obs in unused if obs["fingerprint"] == exp["fingerprint"]), None)
        assert match is not None, (
            "no observed catalogue workbook matched expected "
            f"{exp['name']} title={exp['metadata'].get('title')!r} "
            f"observed={[o['name'] for o in unused]}"
        )
        unused.remove(match)
        pairs.append((exp, match))
    assert not unused, [o["name"] for o in unused]
    return pairs


def assert_catalog_zip_matches(
    expected_books: list[dict],
    observed_payload: bytes,
    *,
    fill_skipped: bool,
    observed_path: str,
    month: str | None = None,
) -> None:
    observed_books = load_zip_workbooks(observed_payload)
    pairs = pair_books(expected_books, observed_books)
    month = month or date.today().strftime("%B, %Y")
    leftover = []
    for exp, obs in pairs:
        assert obs["wb"].sheetnames[-2:] == ["Metadata", "NMDS"]
        assert sheet_grid(obs["ws"], exp["source_max_col"]) == sheet_grid(exp["ws"], exp["source_max_col"])
        assert merges(obs["ws"], exp["source_max_col"]) == merges(exp["ws"], exp["source_max_col"])
        if exp["source_max_col"] < (exp["ws"].max_column or 0):
            assert sheet_grid(obs["ws"], obs["ws"].max_column)[0][exp["source_max_col"]:] == sheet_grid(
                exp["ws"], exp["ws"].max_column
            )[0][exp["source_max_col"]:]
            for r in range(3, exp["ws"].max_row + 1):
                for c in range(exp["source_max_col"] + 1, (exp["ws"].max_column or 0) + 1):
                    got = cell_text(obs["ws"].cell(r, c).value) or "-"
                    want = cell_text(exp["ws"].cell(r, c).value) or "-"
                    assert got == want, (exp["name"], r, c, got, want)
        assert list(obs["metadata"]) == list(exp["metadata"]) or not exp["metadata"]
        if obs["metadata"].get("last_updated"):
            assert obs["metadata"]["last_updated"] in {exp["metadata"].get("last_updated"), month}
        for field in LLM_META_FIELDS:
            if obs["metadata"].get(field) == exp["metadata"].get(field):
                continue
            leftover.append((exp["name"], field, obs["metadata"].get(field), exp["metadata"].get(field)))
    if leftover and not fill_skipped:
        raise AssertionError(f"catalogue metadata mismatch: {leftover}; observed zip {observed_path}")
    if leftover:
        print("metadata fields not reproduced without LLM:", leftover)
