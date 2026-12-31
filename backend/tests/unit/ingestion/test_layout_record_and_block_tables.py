"""Excel layout extractor: record tables, section blocks and merged row groups.

Issue #158: text-heavy record rows under a header were folded into the header.
Issue #159: one table was split at blank rows that open with a section label, and
inside a row group merged down the stub column.
"""

from datetime import datetime

from app.services.ingestion.layout_table_extractor import (
    Config,
    Grid,
    extract_grid,
    grid_from_rows,
)

CFG = Config(recalc_missing_cached=False)


def _rows(table) -> list[list]:
    df = table.raw_df.drop(columns=["_src_row"], errors="ignore")
    return [[None if v is None else str(v) for v in row] for row in df.itertuples(index=False)]


def test_record_rows_under_header_are_data_not_header():
    grid = grid_from_rows([
        ["Customer Master Extract", None, None, None, None, None, None],
        ["Cust ID", "Customer Name", "Contact Email", "Credit Limit", "Website", "Risk Score", "Remarks"],
        ["C001", "Zenith Corp", "info@zenith.com", "500000", "zenith.com", "0.2", None],
        ["C002", "Orbit Ltd", "orbit@mail.com", "N/A", "orbit.io", "#N/A", "email invalid"],
        ["C003", "Pioneer & Sons", "accounts@pioneer.in", "2,50,000", "pioneer.in", "0.55", "Check credit"],
        ["Subtotal", None, None, "750000", None, None, None],
    ])
    [table] = extract_grid(grid, sheet="Sheet1", cfg=CFG)
    assert table.columns == [
        "Cust ID", "Customer Name", "Contact Email", "Credit Limit", "Website", "Risk Score", "Remarks",
    ]
    assert _rows(table)[0][:3] == ["C001", "Zenith Corp", "info@zenith.com"]
    assert len(table.raw_df) == 4


def test_record_row_with_a_date_counts_as_data():
    val = [
        ["ID", "Name", "Email", "City", "Joined", "Orders"],
        ["A1", "Asha", "asha@example.com", "Pune", datetime(2025, 9, 1), 12],
        ["A2", "Bilal", "bilal@example.com", "Delhi", datetime(2025, 9, 2), 7],
    ]
    frm = [[None] * 6 for _ in val]
    [table] = extract_grid(Grid(val, frm, []), sheet="Sheet1", cfg=CFG)
    assert table.columns == ["ID", "Name", "Email", "City", "Joined", "Orders"]
    assert len(table.raw_df) == 2


def test_blank_separated_blocks_with_section_labels_stay_one_table():
    grid = grid_from_rows([
        ["Region / Product", "Units", "Revenue"],
        ["North", None, None],
        ["Widget A", "352", "4883.32"],
        ["Subtotal North", "352", "4883.32"],
        [None, None, None],
        ["South", None, None],
        ["Part Z", "411", "4783.78"],
        ["Subtotal South", "411", "4783.78"],
        [None, None, None],
        ["GRAND TOTAL", "763", "9667.10"],
    ])
    [table] = extract_grid(grid, sheet="Sheet1", cfg=CFG)
    labels = [r[0] for r in _rows(table)]
    assert labels == ["North", "Widget A", "Subtotal North", "South", "Part Z", "Subtotal South", "GRAND TOTAL"]


def test_titled_table_with_its_own_header_after_blank_row_stays_separate():
    grid = grid_from_rows([
        ["District", "Births", "Deaths"],
        ["North", "100", "40"],
        ["South", "120", "50"],
        [None, None, None],
        ["Table 2: Infant deaths by place", None, None],
        ["Place", "Male", "Female"],
        ["Hospital", "10", "12"],
        ["Home", "3", "2"],
    ])
    tables = extract_grid(grid, sheet="Sheet1", cfg=CFG)
    assert len(tables) == 2


def test_group_label_merged_down_stub_column_keeps_rows_together():
    val = [
        ["Field", None, "Asha", "Bilal", "Chen"],
        [None, None, None, None, None],
        ["Personal", "Age", 39, 47, 46],
        [None, "City", "Pune", "Delhi", "Dubai"],
        [None, "Gender", "M", "F", "F"],
        ["Work", "Role", "Lead", "Analyst", "Analyst"],
        [None, "Years Exp", 4, 7, 8],
        [None, "Salary", 700000, 1500000, 1300000],
    ]
    frm = [[None] * 5 for _ in val]
    # zero-based inclusive (r0, c0, r1, c1)
    merges = [(0, 0, 1, 1), (0, 2, 1, 2), (0, 3, 1, 3), (0, 4, 1, 4), (2, 0, 4, 0), (5, 0, 7, 0)]
    [table] = extract_grid(Grid(val, frm, merges), sheet="Sheet1", cfg=CFG)
    assert len(table.raw_df) == 6


def test_total_detection_is_linear_in_rows():
    """Issue #157: each row was reconciled against every row above it (quadratic)."""
    import time

    from app.services.ingestion.layout_table_extractor import detect_totals

    n = 30_000
    grid = grid_from_rows([["Item", "Qty", "Price"]] + [[f"P{i}", str(i % 7 + 1), str(i % 13 + 0.5)] for i in range(n)])
    rows = list(range(1, n + 1))
    t0 = time.perf_counter()
    kinds, _, _ = detect_totals(grid, rows, [0], [1, 2], 0, True, CFG)
    assert time.perf_counter() - t0 < 10      # was minutes; now well under a second
    assert kinds == {}


def test_running_sums_find_the_same_subtotals():
    grid = grid_from_rows([
        ["Item", "Qty", "Price"],
        ["A", "1", "2.5"],
        ["B", "2", "3.5"],
        ["C", "3", "4"],
        ["", "6", "10"],          # unlabelled row equal to the rows above
        ["D", "4", "1"],
        ["E", "5", "2"],
        ["Total", "15", "13"],
    ])
    from app.services.ingestion.layout_table_extractor import detect_totals

    # Same result as before running sums (an unlabelled sum is only a possible total).
    assert detect_totals(grid, list(range(1, 8)), [0], [1, 2], 0, True, CFG) == (
        {7: "total", 4: "possible_total"},
        [],
        {4: "sum-of-rows-above+reconciles", 7: "label+reconciles"},
    )
