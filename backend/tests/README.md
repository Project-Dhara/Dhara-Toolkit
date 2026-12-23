# Backend tests

Run everything from `backend/`. `pytest.ini` puts `backend/` on the import path,
so tests import `app` and `tests.support` directly. Never edit `sys.path` in a test.

## Layout

```
tests/
  conftest.py        env bootstrap; shared fixtures; loads support/postgres.py
  support/           helpers shared by tests (not collected)
    paths.py           every file location a test needs: use these, not __file__
    postgres.py        pg_url / pg_engine / pg_user fixtures
    review_fakes.py    in-memory fakes for the review-table store
    nic_categorical.py helpers for the NIC categorical-column tests
  unit/              fast, no database; mirrors app/
    api/  core/  catalogue/  grouping/  ingestion/  jobs/  metadata/  review/
    classification/{lgd,matching,nco,nic}/
    extraction/pdf/
  integration/       one service against a real PostgreSQL (marked `postgres`)
  e2e/               file → catalogue through the HTTP API (marked `postgres`, `e2e`)
    harness/           drives the steward path and checks the output
    cases/             one folder per input file; see e2e/README.md
  evals/             accuracy on labelled data, with a ratchet baseline
    nic/               NIC eval set, sweep.py report, baseline.json; see its README
  fixtures/          input files shared by unit and integration tests
    classification/  edit_matrix/  excel/  pdf/
```

**Where does a new test go?**

- It needs no database → `unit/<area>/`, in the folder matching the `app/` package it tests.
- It needs PostgreSQL → `integration/`, with `pytestmark = pytest.mark.postgres`.
- It uploads a file and checks the published catalogue → add a case under `e2e/cases/`;
  usually no new test code is needed.
- It measures accuracy on a labelled set → `evals/<name>/`.

Name files after the behaviour, not the ticket: `unit/extraction/pdf/test_blank_total_guard.py`.
Inside a folder, don't repeat its name (`nco/test_matching.py`, not `nco/test_nco_matching.py`).
Input files go in `fixtures/<type>/`, or with the e2e case that uses them, and are
referenced through `tests/support/paths.py`.

`unit/test_layout.py` checks these rules.

## Running

```bash
pytest -m "not postgres and not slow"      # what the CI unit job runs (no database)
pytest -m postgres                          # what the CI integration job runs (needs DATABASE_URL)
pytest tests/unit/classification            # one area
pytest -m "postgres and e2e"                # only the file → catalogue suite
```

The `postgres` tests need a migrated database:

```bash
docker compose up postgres
DATABASE_URL=postgresql://dhara:...@localhost:5432/dhara alembic upgrade head
DATABASE_URL=... pytest -m postgres
```

Without one they skip, with the reason. In CI (`DHARA_REQUIRE_FULL_MATRIX=1`) a skip fails the run.

## Markers

| Marker | Meaning |
|---|---|
| `postgres` | needs a live PostgreSQL; runs in the integration job |
| `e2e` | part of the file → catalogue suite (always also `postgres`) |
| `slow` | long-running; excluded from the unit job |
