"""What the Classify screen saves after Suggest, ported from the frontend.

Source of truth: ``frontend/src/components/console/Classify.jsx`` (the
``nextRows`` mapping after a Suggest run) and ``isStandardCode`` /
``stampSuggestStandard`` in ``frontend/src/lib/classifyColumns.js``. If those
change, change this file in the same PR.

The rules, per value:

* aggregate labels (Total, All, Grand total…) → ``-``
* no match, or ``not_an_occupation`` → ``-`` with the reason
* ``unmatched`` → ``-`` with the reason
* not ``auto_fill`` (needs review, several candidates) → left blank for the
  steward to Confirm; never ``-`` and never a guessed code
* ``auto_fill`` with a real standard code → that code and its title
"""
from __future__ import annotations

import re

_AGGREGATE = re.compile(
    r"^(all|total|grand total|sub ?total|overall|sum)(\s+(occupations|categories|workers|persons|people))?$"
)
_STANDARD_CODE = (
    re.compile(r"^\d{1,4}(?:\.\d+)*$"),
    re.compile(r"^\d{5,6}$"),
    re.compile(r"^[A-V]$"),
)

AUTO_FILLED, NEEDS_REVIEW, NOT_CODED = "auto_filled", "needs_review", "not_coded"


def is_standard_code(code) -> bool:
    text = str(code if code is not None else "").strip()
    return bool(text) and any(p.match(text) for p in _STANDARD_CODE)


def _is_aggregate(value) -> bool:
    return bool(_AGGREGATE.match(re.sub(r"\s+", " ", str(value or "").strip().lower())))


def suggest_outcome(row: dict, match: dict | None) -> tuple[str, dict]:
    """Return (outcome, saved row) for one value, as Classify would save it."""
    if _is_aggregate(row.get("value")):
        return NOT_CODED, {**row, "code": "-", "definition": "-"}
    if not match or match.get("status") == "not_an_occupation":
        reason = (match or {}).get("reason")
        if reason:
            definition = str(reason)
        elif (match or {}).get("status") == "not_an_occupation":
            definition = "Not an occupation"
        else:
            definition = "-"
        return NOT_CODED, {**row, "code": "-", "definition": definition}
    reason = match.get("reason")
    reason_text = str(reason) if reason not in (None, "") else "-"
    if match.get("status") == "unmatched":
        return NOT_CODED, {**row, "code": "-", "definition": reason_text}
    if not match.get("auto_fill"):
        return NEEDS_REVIEW, dict(row)
    code = match.get("code")
    if code in (None, "") or not is_standard_code(code):
        return NOT_CODED, {**row, "code": "-", "definition": reason_text}
    title = match.get("title")
    definition = str(title) if title not in (None, "") else row.get("definition")
    return AUTO_FILLED, {**row, "code": str(code).strip(), "definition": definition}


def apply_suggest(rows: list[dict], matches: dict, marker: str) -> tuple[list[dict], dict[str, str]]:
    """Rows to save and each value's outcome, stamped with the Suggest marker."""
    saved, outcomes = [], {}
    for row in rows:
        outcome, new_row = suggest_outcome(row, matches.get(row.get("value")))
        new_row["suggest_standard"] = marker
        saved.append(new_row)
        outcomes[str(row.get("value"))] = outcome
    return saved, outcomes
