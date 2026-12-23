"""File → catalogue end-to-end cases (ticket #147, scenarios 1, 2, 3 and 5).

Every folder under ``tests/e2e/cases/<scenario>/<case_id>/`` is a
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

    pytest -m "postgres and e2e" tests/integration
"""
from __future__ import annotations

import json
import os

import pytest

from tests.e2e.harness.cases import all_cases, budget_for, case_params, write_budget
from tests.e2e.harness.checks import CHECKS, check_expect, check_generic, check_rows_contain, observed_dir
from tests.e2e.harness.flow import Steward, use_channel
from tests.e2e.harness.variants import KNOWN_FAILING as KNOWN_FAILING_VARIANTS
from tests.e2e.harness.variants import variants_of
from tests.e2e.harness.workbooks import assert_catalogue_matches, load_zip_workbooks

pytestmark = [pytest.mark.postgres, pytest.mark.e2e]

CASES = all_cases()
VARIANTS = variants_of(CASES)
RECORD = os.environ.get("DHARA_E2E_RECORD") == "1"
RECORD_BUDGETS = os.environ.get("DHARA_E2E_RECORD_BUDGETS") == "1"
_RESULTS: dict = {}


def run_case(e2e_api, case):
    """Run a case (or a variant) once per session; later tests reuse the output."""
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
        timing = {"extraction_s": round(result.extraction_s, 2), "total_s": round(result.total_s, 2)}
        (out / f"{case.id}.timing.json").write_text(json.dumps(timing))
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


@pytest.mark.parametrize("case", CASES, ids=[c.id for c in CASES])
def test_case_within_budget(e2e_api, case):
    """Upload to downloaded ZIP must stay within the case's ``budget_s``.

    ``DHARA_E2E_RECORD_BUDGETS=1`` sets each budget from this run instead.
    """
    result = run_case(e2e_api, case)
    if RECORD_BUDGETS:
        write_budget(case, budget_for(result.total_s))
        return
    assert case.budget_s, f"{case.id}: no budget_s; record one with DHARA_E2E_RECORD_BUDGETS=1"
    assert result.total_s <= case.budget_s, (
        f"{case.id} took {result.total_s:.1f}s (extraction {result.extraction_s:.1f}s), "
        f"over its {case.budget_s}s budget: something got slower"
    )


def _variant_params():
    params = []
    for v in VARIANTS:
        reason = KNOWN_FAILING_VARIANTS.get((v.base.id, v.transform))
        marks = [pytest.mark.xfail(strict=True, reason=reason)] if reason else []
        params.append(pytest.param(v, id=v.id, marks=marks))
    return params


@pytest.mark.parametrize("variant", _variant_params())
def test_variant_matches_verified_output(e2e_api, variant):
    """A changed-but-equivalent input gives the base case's reviewed tables."""
    result = run_case(e2e_api, variant)
    assert result.tables, f"{variant.id}: no tables extracted"
    assert_catalogue_matches(
        variant.base.expected_path.read_bytes(), result.zip_bytes, compare_metadata=False
    )
    budget = variant.base.budget_s
    if budget and not RECORD_BUDGETS:
        assert result.total_s <= budget, (
            f"{variant.id} took {result.total_s:.1f}s, over the base case's {budget}s budget"
        )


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
        ],
    )
    for case in CASES
    for check in case.known_failing_checks
]


@pytest.mark.parametrize("case,check", KNOWN_FAILING)
def test_known_failing_check(e2e_api, case, check):
    result = run_case(e2e_api, case)
    CHECKS[check](case, load_zip_workbooks(result.zip_bytes))
