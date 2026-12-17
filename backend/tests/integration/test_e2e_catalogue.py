"""File → catalogue end-to-end cases (ticket #147, scenarios 1, 2, 3 and 5).

Every folder under ``tests/fixtures/e2e/catalogue/<scenario>/<case_id>/`` is a
case: the input file, ``case.yaml`` and (for verified/snapshot cases)
``expected.zip``. Each case is uploaded and taken through Continue → grouping
→ metadata → push → publish → download exactly as a steward would, then:

* every case: generic catalogue checks and the hand-written ``expect`` facts;
* ``checks`` in case.yaml: CSV fidelity, Hindi conversion;
* ``verified`` / ``snapshot``: the catalogue ZIP must match ``expected.zip``;
* ``known_fail``: the case runs under strict xfail, so a fix turns it red
  until someone promotes it;
* ``known_failing_checks``: that one check runs under strict xfail.

The observed ZIP and a table summary (title, rows, columns) are written to
``backend/.e2e-observed/<case_id>.zip`` / ``.tables.json`` (CI uploads them). ``DHARA_E2E_RECORD=1`` rewrites ``expected.zip`` for
verified/snapshot cases instead of comparing; review the diff before
committing.

Run from ``backend/`` with a migrated Postgres::

    pytest -m "postgres and e2e and not large" tests/integration
"""
from __future__ import annotations

import json
import os

import pytest

from tests.e2e.cases import all_cases, case_params
from tests.e2e.checks import CHECKS, check_expect, check_generic, check_rows_contain, observed_dir
from tests.e2e.flow import Steward, use_channel
from tests.e2e.workbooks import assert_catalogue_matches, load_zip_workbooks

pytestmark = [pytest.mark.postgres, pytest.mark.e2e]

CASES = all_cases()
RECORD = os.environ.get("DHARA_E2E_RECORD") == "1"
_RESULTS: dict = {}


def run_case(e2e_api, case):
    """Run a case once per session; later tests reuse the observed output."""
    if case.id not in _RESULTS:
        client, headers, engine = e2e_api
        with use_channel("web"):
            result = Steward(client, headers, engine).to_catalogue(case.input_path, case.upload_type)
        out = observed_dir()
        if result.zip_bytes:
            (out / f"{case.id}.zip").write_bytes(result.zip_bytes)
        summary = [
            {"title": t.get("title"), "rows": len(t.get("rows") or []), "columns": len(t.get("columns") or [])}
            for t in result.tables
        ]
        (out / f"{case.id}.tables.json").write_text(json.dumps(summary, indent=1, ensure_ascii=False))
        _RESULTS[case.id] = result
    return _RESULTS[case.id]


@pytest.mark.parametrize("case", case_params(CASES))
def test_file_reaches_catalogue(e2e_api, case):
    result = run_case(e2e_api, case)
    check_expect(case, result)
    books = check_generic(result)
    check_rows_contain(case, books)
    for name in case.checks:
        CHECKS[name](case, books)
    if not case.compares_zip:
        return
    if RECORD:
        case.expected_path.write_bytes(result.zip_bytes)
        return
    assert_catalogue_matches(case.expected_path.read_bytes(), result.zip_bytes)


KNOWN_FAILING = [
    pytest.param(
        case,
        check,
        id=f"{case.id}:{check}",
        marks=[
            pytest.mark.xfail(
                strict=True,
                reason=next(i for i in case.known_issues if check in i),
            ),
            *([pytest.mark.large] if case.large else []),
        ],
    )
    for case in CASES
    for check in case.known_failing_checks
]


@pytest.mark.parametrize("case,check", KNOWN_FAILING)
def test_known_failing_check(e2e_api, case, check):
    result = run_case(e2e_api, case)
    CHECKS[check](case, load_zip_workbooks(result.zip_bytes))
