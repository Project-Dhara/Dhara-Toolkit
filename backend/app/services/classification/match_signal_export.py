"""Flatten scoring signals for optional Suggest / calibration dumps.

Observability only — does not adjust scores or ranking. Used by
``_build_dump_suggestions``, ``run_nic_calibration``, and ``match_suggest_dump``.
"""

from __future__ import annotations

from typing import Any, Mapping

# Single source of truth for CSV / JSONL signal column order.
SIGNAL_CSV_FIELDS: tuple[str, ...] = (
    "semantic",
    "lexical",
    "fuzzy",
    "rerank",
    "alias",
    "context",
    "hierarchy",
    "methods",
    "evidence_recall",
    "evidence_precision",
    "activity_alignment",
    "activity_status",
    "activity_query",
    "activity_candidate",
)


def _round_float(value: Any) -> Any:
    if value is None or value == "":
        return ""
    try:
        return round(float(value), 3)
    except (TypeError, ValueError):
        return ""


def _methods_cell(raw: Any) -> str:
    if raw is None or raw == "":
        return ""
    if isinstance(raw, (list, tuple)):
        parts = [str(x).strip() for x in raw if str(x).strip()]
        return ";".join(parts)
    return str(raw).strip()


def signal_fields_from_scored_item(item: Mapping[str, Any] | None) -> dict[str, Any]:
    """Extract dump/CSV signal columns from a ``_score_pool`` row or thin dump dict.

    Missing keys → empty string so CSV schemas stay stable. Never recomputes score.
    """
    empty = {key: "" for key in SIGNAL_CSV_FIELDS}
    if not isinstance(item, Mapping):
        return empty

    signals = item.get("signals")
    if not isinstance(signals, Mapping):
        signals = {}

    evidence = item.get("evidence")
    if not isinstance(evidence, Mapping):
        evidence = {}

    # Prefer top-level semantic/lexical/fuzzy; fall back to signals dict.
    semantic = item.get("semantic")
    if semantic is None:
        semantic = signals.get("semantic")
    lexical = item.get("lexical")
    if lexical is None:
        lexical = signals.get("lexical")
    fuzzy = item.get("fuzzy")

    methods_raw = item.get("methods")
    if methods_raw is None and isinstance(item.get("matching_method"), (list, tuple, str)):
        methods_raw = item.get("matching_method")

    activity_status = item.get("activity_status")
    activity_query = item.get("activity_query")
    activity_candidate = item.get("activity_candidate")
    return {
        "semantic": _round_float(semantic),
        "lexical": _round_float(lexical),
        "fuzzy": _round_float(fuzzy),
        "rerank": _round_float(signals.get("rerank")),
        "alias": _round_float(signals.get("alias")),
        "context": _round_float(signals.get("context")),
        "hierarchy": _round_float(signals.get("hierarchy")),
        "methods": _methods_cell(methods_raw),
        "evidence_recall": _round_float(evidence.get("recall")),
        "evidence_precision": _round_float(evidence.get("precision")),
        "activity_alignment": _round_float(item.get("activity_alignment")),
        "activity_status": (
            str(activity_status).strip() if activity_status not in (None, "") else ""
        ),
        "activity_query": (
            str(activity_query).strip() if activity_query not in (None, "") else ""
        ),
        "activity_candidate": (
            str(activity_candidate).strip() if activity_candidate not in (None, "") else ""
        ),
    }
