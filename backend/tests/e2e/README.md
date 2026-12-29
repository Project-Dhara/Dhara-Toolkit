# End-to-end tests: file → catalogue

Regression cases for ticket #147. Each case is one real input file taken the
whole way through the steward path (upload → Continue → grouping → metadata →
push → Classify → publish → download), with its input, its expected catalogue
output and the observed result kept, so every bug we find becomes a repeatable
check.

## Layout

```
tests/e2e/
    test_*.py                       the tests (all need Postgres)
    conftest.py                     the e2e_api fixture (TestClient + steward login)
    harness/                        drives the steward HTTP path and checks the output
    cases/<scenario>/<case_id>/
        <input file>                the file as supplied (original name, byte for byte)
        case.yaml                   what this case is and what must be true
        expected.zip                expected catalogue ZIP (verified / snapshot cases only)
```

Scenarios: `csv`, `excel`, `pdf`, `hindi` (legacy-font Hindi). NIC
classification and desktop/web parity reuse these files and the labelled set
in `tests/evals/nic/`; they have no folder of their own.

| Ticket scenario | Test | Data |
|---|---|---|
| 1 CSV → catalogue | `tests/e2e/test_catalogue.py` | `cases/csv/` |
| 2 Excel → catalogue | same | `cases/excel/` |
| 3 Tabular PDF → catalogue | same | `cases/pdf/` |
| 4 NIC classification → catalogue | `tests/e2e/test_nic_to_catalogue.py` | `tests/evals/nic/` (holdout split) |
| 4 NIC accuracy (no database) | `tests/evals/nic/test_metrics.py` | `tests/evals/nic/` + `baseline.json` |
| 5 Hindi encoding → catalogue | `tests/e2e/test_catalogue.py` | `cases/hindi/` |
| 6 Desktop/web parity | `tests/e2e/test_channel_parity.py` | 4 cases, one per upload path |

## case.yaml

```yaml
id: ts-dirty-data            # = folder name
scenario: excel              # = parent folder
input: TS_Dirty Data.xlsx    # file in this folder (or `generate:` for synthetic inputs)
upload_type: excel           # csv | excel | pdf (legacy .xls uploads as excel)
status: known_fail           # verified | snapshot | smoke | known_fail
budget_s: 20                 # seconds from upload to downloaded ZIP (recorded, see below)
source: Team functional-testing folder (DHARA Toolkit Functional testing data)
expected: expected.zip       # verified / snapshot only
checks: [csv_fidelity]       # optional: csv_fidelity, hindi_converted, hindi_glyphs, lgd_codes
known_failing_checks: [hindi_glyphs]  # optional: run under strict xfail
expect:                      # optional facts a PERSON read off the input file
  tables: 1
  shapes: [[7, 8]]           # (rows, columns) per table, any order
  min_tables: 1
  rows_contain: [["C001", "Zenith Corp", ...]]
  devanagari_cells_min: 27
reason: Values are shifted against their IDs ...   # required for known_fail
known_issues: [...]          # what is wrong or unchecked, with the source of the verdict
```

### Status: how much to trust a case

| Status | Meaning | What runs |
|---|---|---|
| `verified` | A person checked `expected.zip` against the source | full ZIP comparison |
| `snapshot` | `expected.zip` was recorded from the app and **not yet reviewed** | full ZIP comparison (a change detector, not proof of correctness) |
| `smoke` | No expected ZIP yet | generic catalogue checks + `expect` + `checks` |
| `known_fail` | The app gets this wrong today | the same, under strict xfail: a fix turns it red until someone promotes it |

`expect` values must come from reading the input, never from copying app
output. Promote a case (`snapshot` → `verified`) only after someone has checked
the expected ZIP cell by cell against the source.

### What the ZIP comparison ignores

Dataset ids (masked), ZIP entry names, the export month, LLM-written metadata
fields (`description`, `key_statistics`, `remarks`, `geography`), and the
Code/Definition columns Classify appends. Classification is graded by the NIC
tests against labels, not by snapshots. CI and the tests run with no LLM key,
so everything compared is deterministic.

## Running

From `backend/`, with a migrated Postgres (`DATABASE_URL`):

```bash
pytest -m "postgres and e2e" tests/integration                   # what CI runs
pytest -k "ts-dirty-data" tests/e2e/test_catalogue.py
```

Observed output goes to `backend/.e2e-observed/` (`<case_id>.zip` and
`<case_id>.tables.json`); CI uploads it as the `e2e-observed` artifact.

To re-record `expected.zip` for verified/snapshot cases after an intended
change (review the diff, and say why in the PR):

```bash
DHARA_E2E_RECORD=1 pytest -k "<case_id>" tests/e2e/test_catalogue.py
```

Record expected outputs only this way, never by exporting from the app's UI:
a UI export carries a different instance's IDs and product names, so the test
fails on metadata even when every cell is right. To promote a case to
`verified`, record it, have a person check the tables against the source file,
then change the status. Never record a known bug as the expected output: a
case the app gets wrong stays `known_fail` with its issue number.

## Adding a case

1. Make a folder `cases/<scenario>/<case_id>/` and copy the file in unchanged.
2. Write `case.yaml` with `status: smoke`, the source, and any `expect` facts you
   can read off the file (table count, shapes, a few exact rows).
3. If the app gets it wrong, use `status: known_fail` with a `reason`.
4. Record its time budget (below) and run it. `tests/e2e/test_case_files.py`
   (no database) checks the folder is valid.

### Keep every case fast

Every case runs on every PR. An input may be at most 2 MB (checked by
`tests/e2e/test_case_files.py`), and its extraction must finish within 3 minutes
(`EXTRACTION_TIMEOUT_S` in `tests/e2e/harness/flow.py`); in practice aim for under a
minute. A big source file is trimmed, not skipped, and the trimmed version
must still cover everything the full file exercises:

- **PDFs:** keep one or two pages of each layout in the file: a page with no
  table, a scanned page, narrow, wide and very wide tables, pages with two or
  three tables, rotated pages, long tables, and a few consecutive pages where a
  table may continue. List the kept pages in `source`. With PyMuPDF:

  ```python
  import fitz
  doc = fitz.open("full.pdf"); doc.select([p - 1 for p in (1, 4, 12, 23)])
  doc.save("full-pages.pdf", garbage=4, deflate=True)
  ```

- **Big spreadsheets:** keep every sheet and column, cut the rows, and assert
  the exact `shapes` plus the first and last row of each sheet in
  `rows_contain`, so dropped or shifted rows still fail. Synthetic ones are
  built by `tests/e2e/harness/generate.py` (`sales`: 500 + 10,000 rows).

### Time budgets

Every case has a `budget_s`: how long it may take from upload to the
downloaded catalogue ZIP. `test_case_within_budget` fails when a case goes
over, so a change that makes extraction slower shows up in its PR (the timing
of each run is in `.e2e-observed/<case_id>.timing.json`). A budget is 2× a
measured run and at least 20 s (`BUDGET_FACTOR`, `BUDGET_FLOOR_S` in
`harness/cases.py`), so CI noise does not fail small cases. To set or reset
budgets after an intended change (say why in the PR):

```bash
DHARA_E2E_RECORD_BUDGETS=1 pytest -k "within_budget and <case_id>" tests/e2e/test_catalogue.py
```

Lower a budget after making something faster, so the gain is kept.

## Variants of verified cases

`harness/variants.py` rewrites every verified, formula-free Excel input in
ways that must not change the right answer, and
`test_variant_matches_verified_output` checks each variant gives the same
cells and merges as the base case's reviewed ZIP (metadata is not compared;
titles may follow sheet names). Transforms:

- `offset`: the content starts 4 rows down and 3 columns right;
- `rename_sheets`: sheets are called `Data 1`, `Data 2`, ...;
- `restyle`: another font face and size, wider columns (bold, italic and
  indent kept, since they carry meaning);
- `blank_sheet`: an empty sheet comes before the data;
- `formatted_tail`: borders and fills on empty cells below and right of the
  data, which also stretches the sheet's used range.

So a new verified case gets five more tests for free. Variants are built in a
temp dir (`DHARA_E2E_CACHE_DIR`), never committed; a variant ID is
`<case_id>~<transform>`. When the app gets a variant wrong, file an issue
and add the variant to `KNOWN_FAILING` in `harness/variants.py` (strict
xfail). Inputs with formulas are skipped: openpyxl drops cached formula
values on save, so they would load as empty.

## Not in the repo

From the team's functional-testing folder: `DHARA Testing Results.xlsx` (holds
tester names; its verdicts are quoted in `known_issues`), the testing
guidelines `.docx`, the 18 MB `large_sample_data_250k_rows.xlsx` (regenerated
at 10,000 rows as `excel/sales-10k`), the full versions of the five trimmed PDFs
(`pdf/13`, `14`, `1822`, `births-deaths-2024`, `kerala-vital-statistics`), and `Copy of Infant & Mother Death D12-D18-Final.xlsx` (same sheets as
`excel/d12-d18`). Files the sheet mentions but we do not have yet:
`TS_Survey Response.xlsx`, `TS_Mixed.xlsx`, `PayMatrix.pdf`,
`Final S&C 2024-25 …pdf`, `UP SLBC Credit …xls`.

## Desktop parity: what stays manual

The parity test runs the desktop *server* configuration (`DHARA_DESKTOP=1`,
queued jobs, the worker's own claim loop) on Linux. It does not cover the
Electron shell, the bundled Postgres, the NSIS installer or the bundled
embedding model; check those by hand on the Windows build before a release.
