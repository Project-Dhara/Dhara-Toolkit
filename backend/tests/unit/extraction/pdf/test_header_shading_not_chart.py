"""Shaded header cells of a ruled statement table are not chart bars (issue #193)."""

from __future__ import annotations

from app.services.extraction.pdf.confidence_validation.table_confidence import (
    looks_like_chart_candidate,
)
from app.services.extraction.pdf.utils.header_utils import dataframe_from_extracted_rows


class _Rect:
    def __init__(self, x0, y0, x1, y1):
        self.x0, self.y0, self.x1, self.y1 = x0, y0, x1, y1
        self.width = x1 - x0
        self.height = y1 - y0


def _receipts_df():
    rows = [
        ["S. No.", "ITEMS", "2024-25\n(A/c)", "2025-26\n(RE)", "2026-27\n(BE)"],
        ["A.", "REVENUE RECEIPTS", "(₹ Lakh)", "(₹ Lakh)", "(₹ Lakh)"],
        ["1", "Taxes", "5945803\n(95.54)", "6570000\n(91.45)", "7400000\n(90.25)"],
        ["3", "Interest", "15633\n(0.25)", "11936\n(0.16)", "16060\n(0.20)"],
        ["10", "Loan from GOI / Public Debt", "14200", "619625", "1958000"],
        ["11", "Recovery of Loan & Advances", "4797", "53432", "48793"],
    ]
    return dataframe_from_extracted_rows(rows)


def test_shaded_header_cells_are_not_chart_bars():
    class _Page:
        def get_drawings(self):
            # Header cell fills and the highlight boxes behind their text,
            # all within the top ~12% of a 98..690 table.
            rects = []
            for x in (85, 380, 438, 503):
                rects.append({"fill": (0.74, 0.84, 0.93), "rect": _Rect(x, 99, x + 55, 134)})
                rects.append({"fill": (0.74, 0.84, 0.93), "rect": _Rect(x + 5, 107, x + 50, 120)})
                rects.append({"fill": (0.74, 0.84, 0.93), "rect": _Rect(x, 135, x + 55, 171)})
                rects.append({"fill": (0.74, 0.84, 0.93), "rect": _Rect(x + 5, 146, x + 50, 160)})
            return rects

        def get_text(self, *args, **kwargs):
            return "Statement 3.1: Distribution of Gross Receipts"

    is_chart, reason = looks_like_chart_candidate(
        _receipts_df(), page=_Page(), bbox=[85.0, 98.0, 567.0, 690.0],
    )
    assert not is_chart, reason


def test_filled_rects_through_the_body_still_count_as_bars():
    class _Page:
        def get_drawings(self):
            # Bars standing on a baseline near the bottom of the region.
            return [{"rect": _Rect(90 + i * 45, 550 - i * 10, 130 + i * 45, 650)} for i in range(10)]

        def get_text(self, *args, **kwargs):
            return ""

    is_chart, reason = looks_like_chart_candidate(
        _receipts_df(), page=_Page(), bbox=[85.0, 98.0, 567.0, 690.0],
    )
    assert is_chart
    assert "dense filled rectangles" in reason
