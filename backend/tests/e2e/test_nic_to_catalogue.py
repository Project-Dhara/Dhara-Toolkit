"""NIC classification → catalogue (ticket #147, scenario 4).

Upload a CSV of business-activity values at every NIC 2025 hierarchy level
(the ``holdout`` rows of tests/evals/nic plus its negatives), run
Suggest on the column against NIC 2025, save exactly what the Classify screen
would save (tests/e2e/harness/classify.py), publish, download, and check:

1. survival: every value's saved outcome reaches the catalogue unchanged —
   an auto-filled code and its title, a blank code for "needs review" (the
   steward confirms it; nothing is guessed), and ``-`` for "not an activity";
2. the stored classifications return exactly what was saved;
3. accuracy, graded level-aware: no non-activity value is auto-filled, and no
   value is auto-filled with a wrong code beyond the known list in
   ``nic_eval/baseline.json``. Needs-review values are NOT counted as
   failures: a steward choosing among valid suggestions is a human decision.

The generated upload is written to ``backend/.e2e-observed/`` with the
observed catalogue ZIP.
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

import pytest

from tests.e2e.harness.checks import observed_dir
from tests.e2e.harness.classify import AUTO_FILLED, NEEDS_REVIEW, NOT_CODED, apply_suggest
from tests.e2e.harness.flow import Steward, use_channel
from tests.e2e.harness.workbooks import cell_text, load_zip_workbooks
from tests.support.paths import NIC_EVAL_DIR

pytestmark = [pytest.mark.postgres, pytest.mark.e2e]

EVAL = NIC_EVAL_DIR
BASELINE = json.loads((EVAL / "baseline.json").read_text(encoding="utf-8"))
COLUMN = "Industry / business activity"
STANDARD = "nic_2025"


def same_column(a: str, b: str) -> bool:
    """Classify stores ``Industry / business activity`` as ``Industry_/_business_activity``."""
    key = lambda s: re.sub(r"[\W_]+", "", str(s or "").casefold())  # noqa: E731
    return key(a) == key(b)


def _read(name: str) -> list[dict]:
    with (EVAL / name).open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def labelled_values() -> tuple[dict, dict]:
    positives = {
        r["value"]: r for r in _read("nic_positives.csv")
        if r["standard"] == STANDARD and r["split"] == "holdout"
    }
    negatives = {
        r["value"]: r for r in _read("nic_negatives.csv")
        if r["standard"] == STANDARD and r["split"] == "holdout" and r["value"] not in positives
    }
    return positives, negatives


def write_upload(path: Path, values: list[str]) -> Path:
    with path.open("w", encoding="utf-8", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow([COLUMN])
        for value in values:
            writer.writerow([value])
    return path


@pytest.fixture(scope="module")
def nic_run(e2e_api):
    positives, negatives = labelled_values()
    values = list(positives) + list(negatives)
    assert {p["expected_level"] for p in positives.values()} >= {"section", "division", "group", "class", "subclass"}
    upload = write_upload(observed_dir() / "nic-levels-upload.csv", values)
    client, headers, engine = e2e_api
    state = {}

    def classify(steward: Steward, metadata_ids: list[str]) -> None:
        standard_id = steward.standard_id(STANDARD)
        for metadata_id in metadata_ids:
            for column in steward.classifications(metadata_id):
                if not same_column(column.get("name"), COLUMN):
                    continue
                name = column["name"]
                rows = column.get("codes") or []
                state["offered"] = [r.get("value") for r in rows]
                matches = steward.match([r["value"] for r in rows if r.get("value")], standard_id)
                saved, outcomes = apply_suggest(rows, matches, STANDARD)
                steward.save_codes(metadata_id, name, saved)
                state.update(metadata_id=metadata_id, matches=matches, saved=saved, outcomes=outcomes)
        state["stored"] = steward.classifications(state["metadata_id"]) if "metadata_id" in state else []

    with use_channel("web"):
        steward = Steward(client, headers, engine)
        result = steward.to_catalogue(upload, "csv", classify=classify)
    (observed_dir() / "nic-levels.zip").write_bytes(result.zip_bytes)
    assert "saved" in state, f"column {COLUMN!r} was not offered for classification"
    return {**state, "result": result, "values": values, "positives": positives, "negatives": negatives}


# Classify does not offer purely numeric values (years, raw codes) or null
# tokens, and merges values that differ only in letter case into one row.
NOT_OFFERED = re.compile(r"^(\d+|none|null|n/?a|-)$", re.IGNORECASE)


def test_every_value_is_offered_for_classification(nic_run):
    offered = {str(v).casefold() for v in nic_run["offered"]}
    missing = [
        v for v in nic_run["values"]
        if v.casefold() not in offered and not NOT_OFFERED.match(v.strip())
    ]
    assert not missing, f"values not offered in Classify: {missing[:20]}"


def test_suggest_produces_all_three_outcomes(nic_run):
    counts = {o: list(nic_run["outcomes"].values()).count(o) for o in (AUTO_FILLED, NEEDS_REVIEW, NOT_CODED)}
    print("Suggest outcomes:", counts)
    assert all(counts.values()), f"expected auto-filled, needs-review and not-coded values: {counts}"


def test_stored_classifications_round_trip(nic_run):
    stored = next(c for c in nic_run["stored"] if same_column(c.get("name"), COLUMN))
    by_value = {r.get("value"): r for r in stored.get("codes") or []}
    for row in nic_run["saved"]:
        got = by_value.get(row["value"]) or {}
        assert cell_text(got.get("code")) == cell_text(row.get("code")), (row["value"], got, row)
        assert cell_text(got.get("definition")) == cell_text(row.get("definition")), (row["value"], got, row)


def test_saved_outcome_survives_to_catalogue(nic_run):
    books = load_zip_workbooks(nic_run["result"].zip_bytes)
    assert len(books) == 1, [b.name for b in books]
    ws = books[0].ws
    headers = [cell_text(c.value) for c in ws[1]]
    assert "NIC 2025 codes" in headers and "NIC 2025 definition" in headers, headers
    value_col = next(i for i, h in enumerate(headers) if same_column(h, COLUMN)) + 1
    code_col = headers.index("NIC 2025 codes") + 1
    def_col = headers.index("NIC 2025 definition") + 1
    exported = {
        cell_text(ws.cell(r, value_col).value): (cell_text(ws.cell(r, code_col).value), cell_text(ws.cell(r, def_col).value))
        for r in range(2, ws.max_row + 1)
    }
    problems = []
    for row in nic_run["saved"]:
        value, outcome = row["value"], nic_run["outcomes"][row["value"]]
        code, definition = exported.get(value, (None, None))
        if outcome == AUTO_FILLED and (code, definition) != (row["code"], cell_text(row["definition"])):
            problems.append(f"auto-filled {value!r}: catalogue {code!r}/{definition!r}, saved {row['code']!r}")
        elif outcome == NEEDS_REVIEW and code not in ("",):
            problems.append(f"needs-review {value!r}: catalogue shows code {code!r}; it must stay blank for the steward")
        elif outcome == NOT_CODED and code != "-":
            problems.append(f"not-coded {value!r}: catalogue shows {code!r}, expected '-'")
    assert not problems, "\n".join(problems[:20])


def test_no_non_activity_value_is_auto_filled(nic_run):
    auto = [v for v in nic_run["negatives"] if nic_run["outcomes"].get(v) == AUTO_FILLED]
    assert not auto, f"non-activity values auto-filled: {auto}"


def test_auto_filled_codes_are_right_at_the_right_level(nic_run):
    wrong = []
    for value, label in nic_run["positives"].items():
        if nic_run["outcomes"].get(value) != AUTO_FILLED:
            continue
        match = nic_run["matches"][value]
        alts = {a for a in (label.get("acceptable_alternatives") or "").split("|") if a}
        ok = match.get("level") == label["expected_level"] and (
            match.get("code") == label["expected_code"] or match.get("code") in alts
        )
        if not ok and value not in BASELINE[STANDARD]["known_wrong_auto_fills"]:
            wrong.append(f"{value!r}: got {match.get('level')} {match.get('code')}, "
                         f"expected {label['expected_level']} {label['expected_code']}")
    assert not wrong, "new wrong auto-fills:\n" + "\n".join(wrong)
