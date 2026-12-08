"""Generate the edit-matrix fixtures (same logical content in every format).

Run once from backend/ and commit the outputs:
    python tests/fixtures/edit_matrix/make_fixtures.py

Requires openpyxl, PyMuPDF and xlwt (xlwt only for the BIFF ``.xls``; the app
itself reads ``.xls`` through xlrd). Each file holds:

- an edited table: an "Industry" label column with a multi-row label
  ("Machinery &" / "Transport") plus two numeric columns;
- an untouched table (separate sheet / page) used for isolation checks.
  CSV holds a single table, so CSV isolation checks the untouched columns.
"""
from __future__ import annotations

import csv
from pathlib import Path

HERE = Path(__file__).resolve().parent

EDITED_TITLE = "Table 1: Registered factories by industry"
EDITED_HEADER = ["Industry", "Units", "Workers"]
EDITED_ROWS = [
    ["Metal products", 10, 120],
    ["Machinery &", 4, 50],
    ["Transport", None, None],
    ["Food products", 7, 80],
    ["Textiles", 3, 30],
]
OTHER_TITLE = "Table 2: Population by sex"
OTHER_HEADER = ["Sex", "Persons"]
OTHER_ROWS = [["Male", 5200], ["Female", 4900]]


def _write_xlsx(path: Path) -> None:
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Industries"
    ws.append([EDITED_TITLE])
    ws.append(EDITED_HEADER)
    for r in EDITED_ROWS:
        ws.append(r)
    ws2 = wb.create_sheet("Population")
    ws2.append([OTHER_TITLE])
    ws2.append(OTHER_HEADER)
    for r in OTHER_ROWS:
        ws2.append(r)
    wb.save(path)


def _write_xls(path: Path) -> None:
    import xlwt

    wb = xlwt.Workbook()
    for name, title, header, rows in (
        ("Industries", EDITED_TITLE, EDITED_HEADER, EDITED_ROWS),
        ("Population", OTHER_TITLE, OTHER_HEADER, OTHER_ROWS),
    ):
        ws = wb.add_sheet(name)
        ws.write(0, 0, title)
        for j, h in enumerate(header):
            ws.write(1, j, h)
        for i, row in enumerate(rows):
            for j, v in enumerate(row):
                if v is not None:
                    ws.write(2 + i, j, v)
    wb.save(str(path))


def _write_csv(path: Path) -> None:
    with path.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(EDITED_HEADER)
        for r in EDITED_ROWS:
            w.writerow(["" if v is None else v for v in r])


def _draw_table(page, title, header, rows, *, x0=72, y0=90, col_w=150, row_h=22):
    import fitz

    page.insert_text((x0, y0 - 18), title, fontsize=12, fontname="helv")
    all_rows = [header] + [["" if v is None else str(v) for v in r] for r in rows]
    n_cols = len(header)
    width = col_w * n_cols
    for i in range(len(all_rows) + 1):
        y = y0 + i * row_h
        page.draw_line(fitz.Point(x0, y), fitz.Point(x0 + width, y))
    for j in range(n_cols + 1):
        x = x0 + j * col_w
        page.draw_line(fitz.Point(x, y0), fitz.Point(x, y0 + row_h * len(all_rows)))
    for i, row in enumerate(all_rows):
        for j, cell in enumerate(row):
            if cell:
                page.insert_text(
                    (x0 + j * col_w + 6, y0 + i * row_h + 15),
                    str(cell),
                    fontsize=10,
                    fontname="helv",
                )


def _write_pdf(path: Path) -> None:
    import fitz

    doc = fitz.open()
    p1 = doc.new_page()
    _draw_table(p1, EDITED_TITLE, EDITED_HEADER, EDITED_ROWS)
    p2 = doc.new_page()
    _draw_table(p2, OTHER_TITLE, OTHER_HEADER, OTHER_ROWS)
    doc.save(str(path))


def main() -> None:
    _write_xlsx(HERE / "edit_matrix.xlsx")
    _write_xls(HERE / "edit_matrix.xls")
    _write_csv(HERE / "edit_matrix.csv")
    _write_pdf(HERE / "edit_matrix.pdf")


if __name__ == "__main__":
    main()
