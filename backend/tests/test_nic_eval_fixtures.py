"""Integrity checks for the NIC calibration fixtures.

Guards the labelled set against typos: every expected (level, code) must exist
in the bundled hierarchy, and both splits must be populated. These are cheap
checks; they do not run the matcher (see
``tests/fixtures/nic_eval/sweep.py`` for that).
"""
from __future__ import annotations

import csv
import json
import os

import pytest

from app.services.classification.standard_config import NIC_2008, NIC_2025

HERE = os.path.dirname(__file__)
BASE = os.path.join(HERE, "fixtures", "nic_eval")
DATA = os.path.join(os.path.dirname(HERE), "data")

STANDARDS = {
    "nic_2025": (NIC_2025, "Sub_Class_Code"),
    "nic_2008": (NIC_2008, "Sub_Class_Code"),
}


def _read(name):
    with open(os.path.join(BASE, name), encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _nodes(config):
    with open(
        os.path.join(DATA, config.hierarchy_nodes_filename), encoding="utf-8"
    ) as f:
        raw = json.load(f)
    return {(str(n["level"]), str(n["code"])) for n in raw}


def _leaf_codes(config, column):
    with open(
        os.path.join(DATA, config.concordance_filename), encoding="utf-8-sig"
    ) as f:
        return {r[column] for r in csv.DictReader(f) if r.get(column)}


@pytest.mark.parametrize("standard", sorted(STANDARDS))
def test_positive_codes_exist_at_expected_level(standard):
    config, column = STANDARDS[standard]
    nodes = _nodes(config)
    leaves = _leaf_codes(config, column)
    positives = [r for r in _read("nic_positives.csv") if r["standard"] == standard]
    assert positives, f"no positive rows for {standard}"

    for row in positives:
        key = (row["expected_level"], row["expected_code"])
        assert key in nodes, (
            f"{standard}: {row['expected_code']} is not a {row['expected_level']} "
            f"({row['value']!r})"
        )
        assert row["expected_level"] in config.levels
        for alt in filter(None, (row["acceptable_alternatives"] or "").split("|")):
            assert alt in leaves, f"{standard}: unknown alternative {alt}"


def test_negative_standards_are_known_and_expectations_valid():
    allowed_expectations = {"unmatched", "needs_review", "not_an_industry"}
    for row in _read("nic_negatives.csv"):
        assert row["standard"] in STANDARDS, row["standard"]
        assert row["expectation"] in allowed_expectations, row["expectation"]
        assert row["subset"], f"missing subset for {row['value']!r}"


@pytest.mark.parametrize("standard", sorted(STANDARDS))
def test_both_splits_present(standard):
    positives = [r for r in _read("nic_positives.csv") if r["standard"] == standard]
    negatives = [r for r in _read("nic_negatives.csv") if r["standard"] == standard]
    for label, rows in (("positives", positives), ("negatives", negatives)):
        if not rows:
            continue
        splits = {r["split"] for r in rows}
        assert splits == {"calibrate", "holdout"}, (
            f"{standard}/{label}: expected both splits, got {splits}"
        )


def test_no_duplicate_values_within_a_standard():
    for name in ("nic_positives.csv", "nic_negatives.csv"):
        seen = set()
        for row in _read(name):
            key = (row["standard"], row["value"])
            assert key not in seen, f"duplicate {key} in {name}"
            seen.add(key)
