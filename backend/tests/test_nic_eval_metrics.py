"""NIC matching accuracy on the labelled eval set (tests/fixtures/nic_eval).

Runs the real matcher over every labelled value (offline, bundled
concordances, no database or embedding model) and grades it level-aware:
a suggestion must be the expected code AT the expected level.

Hard rules:
* no negative (non-activity) value is ever auto-filled;
* no positive is auto-filled with a wrong or wrong-level code, except the
  ones listed in ``baseline.json`` (strict: fixing one fails until removed);
* level-correct suggestions never drop below ``level_hit_min``.

Needs-review outcomes are not failures here: a steward picks among the
candidates, and a human choice among valid suggestions is not an accuracy
failure. For the full report run ``python tests/fixtures/nic_eval/sweep.py``.
"""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path

import pytest

EVAL = Path(__file__).resolve().parent / "fixtures" / "nic_eval"
BASELINE = json.loads((EVAL / "baseline.json").read_text(encoding="utf-8"))


def _sweep_module():
    spec = importlib.util.spec_from_file_location("nic_eval_sweep", EVAL / "sweep.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(scope="module")
def sweep():
    return _sweep_module()


@pytest.fixture(scope="module")
def graded(sweep):
    """{standard: (positives, negatives)} graded by the sweep's own rules."""
    from app.services.classification import nco_matching as matching
    from app.services.classification.standard_config import get_config

    positives = sweep._read(EVAL / "nic_positives.csv")
    negatives = sweep._read(EVAL / "nic_negatives.csv")
    out = {}
    try:
        for standard in ("nic_2025", "nic_2008"):
            config = get_config(standard)
            _rows, _nodes, registry = sweep._load_standard(config)
            pos = [
                {**sweep.grade_positive(r, matching.match_occupation(None, r["value"]), config, registry), "value": r["value"]}
                for r in positives
                if r["standard"] == standard
            ]
            neg = [
                {**sweep.grade_negative(r, matching.match_occupation(None, r["value"])), "value": r["value"]}
                for r in negatives
                if r["standard"] == standard
            ]
            out[standard] = (pos, neg)
    finally:
        # Leave the process on the default standard for the tests that follow.
        matching.clear_codes_cache()
        matching.set_active_config_key("nco_2015")
    return out


@pytest.mark.parametrize("standard", ["nic_2025", "nic_2008"])
def test_no_negative_is_auto_filled(graded, standard):
    _pos, neg = graded[standard]
    auto = [r["value"] for r in neg if r["hard_fail"]]
    assert not auto, f"{standard}: non-activity values auto-filled with a code: {auto}"


@pytest.mark.parametrize("standard", ["nic_2025", "nic_2008"])
def test_wrong_auto_fills_do_not_grow(graded, standard):
    pos, _neg = graded[standard]
    wrong = sorted(r["value"] for r in pos if r["auto"] and not r["level_hit"])
    known = sorted(BASELINE[standard]["known_wrong_auto_fills"])
    new = sorted(set(wrong) - set(known))
    fixed = sorted(set(known) - set(wrong))
    assert not new, f"{standard}: new wrong auto-fills (confident wrong codes): {new}"
    assert not fixed, (
        f"{standard}: these no longer auto-fill wrongly; remove them from "
        f"tests/fixtures/nic_eval/baseline.json: {fixed}"
    )


@pytest.mark.parametrize("standard", ["nic_2025", "nic_2008"])
def test_level_accuracy_does_not_drop(graded, standard):
    pos, _neg = graded[standard]
    hits = sum(r["level_hit"] for r in pos)
    floor = BASELINE[standard]["level_hit_min"]
    print(f"{standard}: level-correct {hits}/{len(pos)} (floor {floor})")
    assert hits >= floor, (
        f"{standard}: level-correct suggestions fell to {hits}/{len(pos)} (floor {floor}). "
        "Run tests/fixtures/nic_eval/sweep.py for the per-subset report."
    )
