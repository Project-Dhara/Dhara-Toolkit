"""Golden snapshot of LGD matching behaviour.

Adding a state's LGD data (or changing the loader / matcher) must not quietly
change how existing labels resolve. This test replays a fixed label corpus
through ``match_lgd_values`` and the column probe, then compares the result
with ``golden/lgd_matches.json``.

When a change is intended, regenerate the snapshot and review the diff in the PR::

    LGD_GOLDEN_UPDATE=1 python -m pytest tests/unit/classification/lgd/test_golden_matches.py

The label list is stored in the snapshot itself, so new data never changes
which labels are checked; it can only change their results.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from app.services.classification.lgd_column_probe import probe_lgd_labels
from app.services.classification.lgd_matching import (
    get_lgd_directory,
    match_lgd_values,
    reset_lgd_directory_cache,
)

GOLDEN_PATH = Path(__file__).parent / "golden" / "lgd_matches.json"
_UPDATE = os.environ.get("LGD_GOLDEN_UPDATE") == "1"

# Hand-picked labels: forms used in Delhi tables and existing tests.
_CURATED_LABELS = [
    "Delhi", "NCT of Delhi", "NCT Delhi", "New Delhi", "Old Delhi", "DL",
    "North", "South", "East", "West", "Central", "North East", "North West",
    "South East", "South West", "Outer North", "Shahdara", "Northeast",
    "NDMC", "ndmc", "N.D.M.C", "MCD", "M.C.D.", "Municipal Corporation of Delhi",
    "E.D.M.C", "EDMC", "S.D.M.C", "SDMC", "Delhi cantt", "Delhi cant", "Delhi Cantt.",
    "Shahbad Daulatpur", "Tehri Daulatpur", "Narela", "Badarpur", "Ward",
    "Maharastra", "West Bangal", "Chattisgarh", "Telengana", "Uttrakhand",
    "Orissa", "Pondicherry", "Uttaranchal", "Tamilnadu", "Bihar", "Maharashtra",
    "Kerala", "Goa", "Up Nagar", "Ar Rahman", "A.S.",
]

# Labels that look like data but are not places. They are snapshotted like
# everything else, and the ones in _NEVER_AUTOFILL must never auto-fill.
_NOT_PLACE_LABELS = [
    "Total", "Grand Total", "All", "All Districts", "India", "Urban", "Rural",
    "Male", "Female", "Others", "Not stated", "NA", "Yes", "No",
    "0", "00", "000000", "1", "7", "30", "100", "551", "793", "2011", "2024-25",
    "Pale", "Ella", "Colva", "Ponda", "Moira",
]
_NEVER_AUTOFILL = [
    "Total", "Grand Total", "All", "All Districts", "Urban", "Rural",
    "Male", "Female", "Others", "Not stated", "NA", "Yes", "No",
    "0", "00", "000000",
]

# Whole-column batches: state-abbrev matching depends on the other values.
_BATCHES = {
    "state_abbrevs": ["TN", "UP", "WB", "MH", "GJ", "RJ", "KL", "PB", "GA", "DL"],
    "state_abbrevs_dotted": ["tn", "Tn", "T.N.", "U.P.", "W.B.", "UP", "WB", "MH"],
    "state_abbrevs_short": ["UP", "AS", "MP"],
    "delhi_districts": ["North", "South", "East", "West", "Central", "Shahdara"],
    "delhi_agencies": ["NDMC", "MCD", "Delhi Cantt", "Rural", "Urban"],
}

# Column-probe batches (is this column offered for Suggest LGD?).
_PROBES = {
    "states": ["Delhi", "Kerala", "Maharashtra", "Bihar"],
    "states_misspelled": ["Maharastra", "Orissa", "Pondicherry", "West Bangal", "Tamilnadu"],
    "delhi_districts": ["North", "South", "East", "West", "Central", "Shahdara"],
    "sex": ["Male", "Female"],
    "disease": ["Malaria", "Dengue", "Typhoid"],
    "vehicle": ["Car", "Bus", "Truck"],
    "two_places_of_ten": ["Delhi", "Kerala"] + [f"person-{i}" for i in range(8)],
    "aggregates": ["Delhi", "Kerala", "TOTAL", "All", "India"],
    "common_words": ["Pale", "Ella", "Total", "Urban", "Rural", "Other"],
}


def _summary(match: dict[str, Any] | None) -> dict[str, Any] | None:
    """The parts of a match that a steward would notice changing."""
    if not match:
        return None
    return {
        "kind": match.get("kind"),
        "entity_type": match.get("entity_type"),
        "code": str(match.get("code") or match.get("lgd_code") or "") or None,
        "title": match.get("title") or match.get("name_english"),
        "hierarchy": match.get("hierarchy"),
        "auto_fill": bool(match.get("auto_fill")),
        "ambiguous": bool(match.get("ambiguous")),
        "candidates": [
            f"{c.get('entity_type')}:{c.get('code') or c.get('lgd_code')}"
            for c in (match.get("candidates") or [])
        ],
    }


def _delhi_corpus() -> list[str]:
    """Delhi place names from the directory: all upper levels, a sample of the rest."""
    directory = get_lgd_directory()
    by_type: dict[str, list[str]] = {}
    for rec in directory.entities:
        etype = str(rec.get("entity_type") or "")
        parts = rec.get("hierarchy_parts") or {}
        in_delhi = (
            str(parts.get("state") or "").casefold() == "delhi"
            or etype in {"local_body", "cantonment_board", "ward"}
            or (etype == "state" and str(rec.get("lgd_code")) == "7")
        )
        if not in_delhi:
            continue
        name = str(rec.get("name_english") or "").strip()
        if name:
            by_type.setdefault(etype, []).append(name)
    labels: list[str] = []
    for etype, names in sorted(by_type.items()):
        names = sorted(set(names))
        if etype in {"village", "ward"}:
            names = names[::5]
        labels.extend(names)
    return labels


def _build_corpus() -> list[str]:
    return list(dict.fromkeys(_CURATED_LABELS + _NOT_PLACE_LABELS + _delhi_corpus()))


def _run(labels: list[str]) -> dict[str, Any]:
    reset_lgd_directory_cache()
    singles = {label: _summary(match_lgd_values([label]).get(label)) for label in labels}
    batches = {}
    for name, batch in _BATCHES.items():
        result = match_lgd_values(batch)
        batches[name] = {label: _summary(result.get(label)) for label in batch}
    probes = {}
    for name, values in _PROBES.items():
        probe = probe_lgd_labels(values)
        probes[name] = {
            "lgd_hits": probe.get("lgd_hits"),
            "lgd_eligible": probe.get("lgd_eligible"),
            "lgd_matchable": probe.get("lgd_matchable"),
        }
    return {"labels": labels, "singles": singles, "batches": batches, "probes": probes}


def _load_golden() -> dict[str, Any] | None:
    if not GOLDEN_PATH.is_file():
        return None
    return json.loads(GOLDEN_PATH.read_text(encoding="utf-8"))


def _write_golden(payload: dict[str, Any]) -> None:
    GOLDEN_PATH.parent.mkdir(parents=True, exist_ok=True)
    GOLDEN_PATH.write_text(
        json.dumps(payload, indent=1, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def test_lgd_matches_equal_golden_snapshot():
    golden = _load_golden()
    if _UPDATE:
        # Keep the stored label list; only add labels from the current corpus.
        labels = list(dict.fromkeys((golden or {}).get("labels", []) + _build_corpus()))
        _write_golden(_run(labels))
        return
    assert golden is not None, (
        f"missing {GOLDEN_PATH}; generate it with LGD_GOLDEN_UPDATE=1"
    )
    current = _run(golden["labels"])
    for section in ("singles", "batches", "probes"):
        changed = sorted(
            key for key in set(golden[section]) | set(current[section])
            if golden[section].get(key) != current[section].get(key)
        )
        assert not changed, (
            f"LGD {section} changed for {len(changed)} label(s), e.g. "
            + "; ".join(
                f"{k!r}: {golden[section].get(k)} -> {current[section].get(k)}"
                for k in changed[:5]
            )
            + ". If intended, rerun with LGD_GOLDEN_UPDATE=1 and review the diff."
        )


def test_non_place_labels_never_autofill():
    reset_lgd_directory_cache()
    for label in _NEVER_AUTOFILL:
        match = match_lgd_values([label]).get(label)
        assert not (match and match.get("auto_fill")), (label, _summary(match))
