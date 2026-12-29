"""Discover and validate e2e catalogue cases.

Each case is a folder under ``tests/e2e/cases/<scenario>/<case_id>/``
holding the input file (original name, byte for byte), ``case.yaml`` and, for
``verified`` / ``snapshot`` cases, ``expected.zip``. See the README there.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

import pytest
import yaml
from tests.support.paths import E2E_CASES_DIR

CATALOGUE = E2E_CASES_DIR

SCENARIOS = ("csv", "excel", "pdf", "hindi")
STATUSES = ("verified", "snapshot", "smoke", "known_fail")
UPLOAD_TYPES = ("csv", "excel", "pdf")
CHECKS = ("csv_fidelity", "hindi_converted", "hindi_glyphs", "lgd_codes")
_KEYS = {
    "id", "scenario", "input", "upload_type", "status", "source", "expected",
    "checks", "known_failing_checks", "expect", "known_issues", "reason",
    "notes", "generate", "budget_s",
}
_EXPECT_KEYS = {"tables", "shapes", "min_tables", "rows_contain", "devanagari_cells_min"}


@dataclass(frozen=True)
class Case:
    id: str
    scenario: str
    folder: Path
    input: str
    upload_type: str
    status: str
    source: str
    expected: Optional[str] = None
    checks: tuple[str, ...] = ()
    known_failing_checks: tuple[str, ...] = ()
    generate: str = ""
    expect: dict[str, Any] = field(default_factory=dict)
    known_issues: tuple[str, ...] = ()
    reason: str = ""
    budget_s: Optional[int] = None

    @property
    def input_path(self) -> Path:
        if self.generate:
            from tests.e2e.harness.generate import generated_input

            return generated_input(self.generate, self.input)
        return self.folder / self.input

    @property
    def expected_path(self) -> Optional[Path]:
        return self.folder / self.expected if self.expected else None

    @property
    def compares_zip(self) -> bool:
        return self.status in ("verified", "snapshot")


def _fail(folder: Path, message: str):
    raise ValueError(f"{folder}/case.yaml: {message}")


def load_case(folder: Path) -> Case:
    raw = yaml.safe_load((folder / "case.yaml").read_text(encoding="utf-8")) or {}
    unknown = set(raw) - _KEYS
    if unknown:
        _fail(folder, f"unknown keys {sorted(unknown)}")
    for key in ("id", "scenario", "input", "upload_type", "status", "source"):
        if not raw.get(key):
            _fail(folder, f"missing {key!r}")
    if raw["id"] != folder.name:
        _fail(folder, f"id {raw['id']!r} must equal the folder name {folder.name!r}")
    if raw["scenario"] != folder.parent.name or raw["scenario"] not in SCENARIOS:
        _fail(folder, f"scenario {raw['scenario']!r} must be the parent folder, one of {SCENARIOS}")
    if raw["status"] not in STATUSES:
        _fail(folder, f"status must be one of {STATUSES}")
    if raw["upload_type"] not in UPLOAD_TYPES:
        _fail(folder, f"upload_type must be one of {UPLOAD_TYPES}")
    if raw["status"] in ("verified", "snapshot") and not raw.get("expected"):
        _fail(folder, f"status {raw['status']!r} needs an expected ZIP")
    if raw["status"] == "known_fail" and not raw.get("reason"):
        _fail(folder, "status 'known_fail' needs a reason")
    checks = tuple(raw.get("checks") or ())
    bad_checks = set(checks) - set(CHECKS)
    if bad_checks:
        _fail(folder, f"unknown checks {sorted(bad_checks)}; known: {CHECKS}")
    failing = tuple(raw.get("known_failing_checks") or ())
    bad_failing = set(failing) - set(CHECKS)
    if bad_failing:
        _fail(folder, f"unknown known_failing_checks {sorted(bad_failing)}")
    if set(failing) & set(checks):
        _fail(folder, "a check is either in checks or in known_failing_checks, not both")
    for name in failing:
        if not any(name in issue for issue in raw.get("known_issues") or ()):
            _fail(folder, f"known failing check {name!r} needs a known_issues line naming it")
    if raw.get("generate"):
        from tests.e2e.harness.generate import GENERATORS

        if raw["generate"] not in GENERATORS:
            _fail(folder, f"unknown generator {raw['generate']!r}; known: {sorted(GENERATORS)}")
    elif not (folder / raw["input"]).is_file():
        _fail(folder, f"input file {raw['input']!r} is missing from the case folder")
    budget = raw.get("budget_s")
    if budget is not None and (isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0):
        _fail(folder, "budget_s must be a whole number of seconds above 0")
    expect = dict(raw.get("expect") or {})
    bad_expect = set(expect) - _EXPECT_KEYS
    if bad_expect:
        _fail(folder, f"unknown expect keys {sorted(bad_expect)}")
    return Case(
        id=raw["id"],
        scenario=raw["scenario"],
        folder=folder,
        input=raw["input"],
        upload_type=raw["upload_type"],
        status=raw["status"],
        source=raw["source"],
        expected=raw.get("expected"),
        checks=checks,
        known_failing_checks=failing,
        generate=raw.get("generate") or "",
        expect=expect,
        known_issues=tuple(raw.get("known_issues") or ()),
        reason=raw.get("reason") or "",
        budget_s=budget,
    )


def all_cases() -> list[Case]:
    cases = [load_case(p.parent) for p in sorted(CATALOGUE.glob("*/*/case.yaml"))]
    ids = [c.id for c in cases]
    dupes = {i for i in ids if ids.count(i) > 1}
    if dupes:
        raise ValueError(f"duplicate e2e case ids: {sorted(dupes)}")
    return cases


def case_by_id(case_id: str) -> Case:
    for case in all_cases():
        if case.id == case_id:
            return case
    raise KeyError(case_id)


def case_params(cases: list[Case]) -> list:
    """pytest params with strict-xfail marks applied to known failures."""
    params = []
    for case in cases:
        marks = []
        if case.status == "known_fail":
            marks.append(pytest.mark.xfail(strict=True, reason=case.reason))
        params.append(pytest.param(case, id=case.id, marks=marks))
    return params


# A case's time budget is BUDGET_FACTOR times its measured run, and never
# under BUDGET_FLOOR_S, so CI noise on small cases cannot fail the suite.
BUDGET_FACTOR = 2.0
BUDGET_FLOOR_S = 20


def budget_for(seconds: float) -> int:
    return max(BUDGET_FLOOR_S, math.ceil(seconds * BUDGET_FACTOR))


def write_budget(case: Case, budget_s: int) -> None:
    """Set ``budget_s`` in the case's case.yaml, leaving the other lines as written."""
    path = case.folder / "case.yaml"
    lines = [ln for ln in path.read_text(encoding="utf-8").splitlines() if not ln.startswith("budget_s:")]
    at = next(i for i, ln in enumerate(lines) if ln.startswith("status:")) + 1
    lines.insert(at, f"budget_s: {budget_s}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
