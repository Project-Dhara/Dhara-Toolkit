"""Variants of verified Excel cases whose correct output is already known.

Each transform changes a verified input in a way a real file might differ
(the table starts lower down, sheets have other names, other fonts, an extra
empty sheet, formatting left on empty cells) without changing what the right
tables are. So a variant must give the same cells and merges as its base
case's reviewed ``expected`` ZIP, and nobody has to review it again.
Metadata (titles, product names) may follow sheet names, so it is not
compared for variants.

Only formula-free inputs are used: openpyxl drops the cached value of every
formula when it saves, so a rewritten workbook with formulas would load as
empty cells. Variants are built in a temp dir at test time, never committed.
"""
from __future__ import annotations

import os
import tempfile
from copy import copy
from dataclasses import dataclass
from pathlib import Path

from openpyxl import load_workbook
from openpyxl.styles import Border, Font, PatternFill, Side
from openpyxl.utils import column_index_from_string, get_column_letter
from openpyxl.worksheet.cell_range import CellRange

from tests.e2e.harness.cases import Case

_VERSION = 1


def _offset(wb, rows: int = 4, cols: int = 3) -> None:
    """Move every sheet's content down and right, with its merges and sizes."""
    for ws in wb.worksheets:
        merged = [CellRange(r.coord) for r in ws.merged_cells.ranges]
        for rng in merged:
            ws.unmerge_cells(rng.coord)
        heights = {r: d.height for r, d in ws.row_dimensions.items() if d.height}
        widths = {
            column_index_from_string(k): d.width
            for k, d in ws.column_dimensions.items() if d.width and ":" not in k
        }
        ws.move_range(ws.dimensions, rows=rows, cols=cols)
        for rng in merged:
            rng.shift(col_shift=cols, row_shift=rows)
            ws.merge_cells(rng.coord)
        for r, h in heights.items():
            ws.row_dimensions[r + rows].height = h
        for c, w in widths.items():
            ws.column_dimensions[get_column_letter(c + cols)].width = w


def _rename_sheets(wb) -> None:
    for i, ws in enumerate(wb.worksheets, start=1):
        ws.title = f"Data {i}"


def _restyle(wb) -> None:
    """Other font face and size and wider columns; bold, italic and indent kept."""
    for ws in wb.worksheets:
        for row in ws.iter_rows():
            for cell in row:
                f = cell.font
                cell.font = Font(
                    name="Courier New", size=(f.size or 11) + 2, bold=f.b, italic=f.i,
                    underline=f.u, color=copy(f.color),
                )
        for letter, dim in list(ws.column_dimensions.items()):
            if dim.width:
                dim.width = dim.width * 1.5


def _blank_sheet(wb) -> None:
    """An empty sheet before the data, as files often have."""
    wb.create_sheet("Notes", 0)


def _formatted_tail(wb, rows: int = 300, cols: int = 15) -> None:
    """Borders and fills left on empty cells below and right of the data."""
    side = Side(style="thin")
    border, fill = Border(left=side, right=side, top=side, bottom=side), PatternFill("solid", fgColor="FFF2CC")
    for ws in wb.worksheets:
        last_row, last_col = ws.max_row, ws.max_column
        for r in range(1, last_row + rows + 1):
            start = last_col + 1 if r <= last_row else 1
            for c in range(start, last_col + cols + 1):
                cell = ws.cell(r, c)
                cell.border, cell.fill = border, fill


TRANSFORMS = {
    "offset": _offset,
    "rename_sheets": _rename_sheets,
    "restyle": _restyle,
    "blank_sheet": _blank_sheet,
    "formatted_tail": _formatted_tail,
}

# (case id, transform) → why the app gets this variant wrong. Each runs under
# strict xfail: name the issue, and remove the line when it is fixed.
KNOWN_FAILING: dict[tuple[str, str], str] = {}


@dataclass(frozen=True)
class Variant:
    base: Case
    transform: str

    @property
    def id(self) -> str:
        return f"{self.base.id}~{self.transform}"

    @property
    def upload_type(self) -> str:
        return self.base.upload_type

    @property
    def input_path(self) -> Path:
        root = Path(os.environ.get("DHARA_E2E_CACHE_DIR") or Path(tempfile.gettempdir()) / "dhara-e2e-inputs")
        path = root / f"variants-v{_VERSION}" / self.base.id / self.transform / self.base.input
        if not path.is_file():
            path.parent.mkdir(parents=True, exist_ok=True)
            wb = load_workbook(self.base.input_path)
            TRANSFORMS[self.transform](wb)
            partial = path.with_name(path.name + ".partial.xlsx")
            wb.save(partial)
            partial.replace(path)
        return path


def has_formulas(path: Path) -> bool:
    wb = load_workbook(path)
    return any(c.data_type == "f" for ws in wb.worksheets for row in ws.iter_rows() for c in row)


def variants_of(cases: list[Case]) -> list[Variant]:
    """Every transform of every verified, formula-free Excel case."""
    bases = [
        c for c in cases
        if c.status == "verified" and c.upload_type == "excel" and not c.generate
        and c.input.lower().endswith(".xlsx") and not has_formulas(c.input_path)
    ]
    return [Variant(base, name) for base in bases for name in TRANSFORMS]
