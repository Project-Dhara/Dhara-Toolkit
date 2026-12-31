"""Statement tables whose rows were glued into one cell (issue #190).

lines_strict missed the inner column rules and glued each row into its first
cell; dedupe must prefer the lines grid that fills the cells. A labelled
numeric grid with year headers is a table, not a chart.
"""

from __future__ import annotations

import pandas as pd

from app.services.extraction.pdf.confidence_validation.table_confidence import (
    looks_like_chart_candidate,
)
from app.services.extraction.pdf.utils.header_utils import dataframe_from_extracted_rows
from app.services.extraction.pdf.utils.pymupdf import (
    _is_substantially_richer,
    dedupe_candidates_by_bbox,
)

_N = 15
_YEARS = ["2019-20", "2020-21", "2021-22"]


def _lines_rows():
    """Two-level header (year over Delhi / All India) and filled value cells."""
    top = ["SECTORS"]
    leaf = [None]
    for y in _YEARS:
        top += [y, None]
        leaf += ["Delhi", "All\nIndia"]
    rows = [top, leaf]
    for i, label in enumerate(["1. Agriculture,\nForestry & Fishing", "2. Mining &\nquarrying",
                               "3. Manufacturing", "5. Construction"]):
        rows.append([label] + [f"{i}.{j}" for j in range(len(_YEARS) * 2)])
    return rows


def _glued_rows():
    """Same table, but every row's text sits in its first cell."""
    n = len(_YEARS) * 2 + 1
    rows = [[" ".join(_YEARS) + "\nSECTORS Delhi India Delhi India Delhi India"] + [None] * (n - 1)]
    for i, label in enumerate(["1. Agriculture, Forestry & Fishing", "2. Mining & quarrying",
                               "3. Manufacturing", "5. Construction"]):
        rows.append([label + " " + " ".join(f"{i}.{j}" for j in range(n - 1))] + [None] * (n - 1))
    rows[-1] = ["5. Construction"] + [f"3.{j}" for j in range(n - 1)]
    return rows


def test_lines_grid_replaces_glued_strict_grid_of_same_width():
    strict = dataframe_from_extracted_rows(_glued_rows())
    lines = dataframe_from_extracted_rows(_lines_rows())
    assert strict.shape[1] == lines.shape[1]
    strict_c = {"page": 1, "method": "pymupdf_lines_strict", "df": strict, "bbox": [38, 64, 565, 394]}
    lines_c = {"page": 1, "method": "pymupdf_lines", "df": lines, "bbox": [38, 64, 565, 394]}
    assert _is_substantially_richer(lines_c, strict_c)
    kept = dedupe_candidates_by_bbox([strict_c, lines_c])
    assert [c["method"] for c in kept] == ["pymupdf_lines"]
    meta = kept[0]["df"].attrs["dhara_column_meta"]
    assert meta[1]["header_path"] == ["2019-20", "Delhi"]
    assert meta[2]["header_path"] == ["2019-20", "All India"]


def test_glued_strict_grid_does_not_replace_filled_lines_grid():
    strict = dataframe_from_extracted_rows(_glued_rows())
    lines = dataframe_from_extracted_rows(_lines_rows())
    strict_c = {"page": 1, "method": "pymupdf_lines_strict", "df": strict, "bbox": [38, 64, 565, 394]}
    lines_c = {"page": 1, "method": "pymupdf_lines", "df": lines, "bbox": [38, 64, 565, 394]}
    assert not _is_substantially_richer(strict_c, lines_c)


def test_labelled_grid_with_year_headers_is_not_chart():
    years = [f"20{11 + i}-{12 + i}" for i in range(11)] + [
        "2022-23\n(3rd RE)", "2023-24\n(2nd RE)", "2024-25\n(1st RE)", "2025-26\n(AE)",
    ]
    rows = [
        ["Price"] + years,
        ["Current"] + [str(343798 + i * 1000) for i in range(15)],
        ["Constant"] + [str(343798 + i * 900) for i in range(15)],
    ]
    df = dataframe_from_extracted_rows(rows)
    assert df.shape == (2, 16)
    is_chart, reason = looks_like_chart_candidate(df)
    assert not is_chart, reason


def test_unlabelled_numeric_grid_is_still_chart():
    # Same shape, but no row labels: chart value crumbs, not a table.
    cols = [str(10_000 + i * 17) for i in range(16)]
    rows = [[str((i * 3 + j) % 10) for j in range(16)] for i in range(2)]
    is_chart, _ = looks_like_chart_candidate(pd.DataFrame(rows, columns=cols))
    assert is_chart
