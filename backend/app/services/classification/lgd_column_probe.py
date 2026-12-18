"""Shared LGD name-hit probe for Classify chips, title places, and export.

Chip keep uses exact / normalized directory name hits, plus a unique state/UT
hit from the full search cascade (including fuzzy). Village/district fuzzy
hits do not count, so Sex/Age-style labels cannot open Suggest LGD. Suggest
LGD still runs the full Directory.search cascade. The denominator is the eligible sample:
deterministic stratified sample after dropping aggregates, India, and
digit-only / index labels.
"""
from __future__ import annotations

import re
from typing import Any, Iterable, Optional, Sequence

from app.services.classification.column_match_probe import stratified_sample
from app.services.classification.lgd_directory import compact_name, normalize_name
from app.services.classification.residual_profiles import (
    CLASSIFY_AGGREGATE_LABELS,
    normalize_for_residual,
)

LGD_MIN_HITS = 2
LGD_MIN_HIT_RATE = 0.3
_DIGIT_INDEX_RE = re.compile(r"^[\s.\-_/()]*\d+[\s.\-_/()]*$")


def raw_value_labels(values: Any) -> list[str]:
    """Stored source labels only. Never copy a code into value."""
    if values is None:
        return []
    if isinstance(values, str):
        text = values.strip()
        return [text] if text else []
    if isinstance(values, dict):
        if any(k in values for k in ("code", "value", "definition")):
            text = str(values.get("value") or "").strip()
            return [text] if text else []
        nested = values.get("values")
        if isinstance(nested, list):
            return raw_value_labels(nested)
        return []
    if not isinstance(values, (list, tuple)):
        text = str(values).strip()
        return [text] if text else []
    out: list[str] = []
    for entry in values:
        if isinstance(entry, dict):
            text = str(entry.get("value") or "").strip()
        else:
            text = str(entry or "").strip()
        if text:
            out.append(text)
    return out


def is_digit_or_index_label(text: str) -> bool:
    raw = str(text or "").strip()
    if not raw:
        return True
    return bool(_DIGIT_INDEX_RE.fullmatch(raw))


def is_lgd_aggregate_label(text: str) -> bool:
    norm = normalize_for_residual(text)
    if not norm:
        return False
    if norm in CLASSIFY_AGGREGATE_LABELS:
        return True
    return norm == "india"


def eligible_lgd_labels(sample: Sequence[str]) -> list[str]:
    return [
        label for label in sample
        if not is_lgd_aggregate_label(label) and not is_digit_or_index_label(label)
    ]


def _unique_state_search_hit(directory: Any, label: str) -> bool:
    """True when Directory.search yields exactly one state/UT LGD code."""
    search = getattr(directory, "search", None)
    if not callable(search):
        return False
    packed = search(label)
    matches = packed.get("matches") or [] if isinstance(packed, dict) else []
    codes: set[str] = set()
    for hit in matches:
        if not isinstance(hit, dict):
            continue
        if str(hit.get("entity_type") or "") != "state":
            continue
        code = str(hit.get("lgd_code") or "").strip()
        if code:
            codes.add(code)
    return len(codes) == 1


def lgd_name_hit(directory: Any, label: str) -> bool:
    """True on exact/normalized names, or a unique state/UT search hit.

    General fuzzy village/district hits stay excluded so chip keep does not
    degrade. Misspelled state labels can still open Suggest LGD.
    """
    raw = str(label or "").strip()
    if not raw or directory is None:
        return False
    folded = normalize_name(raw)
    lookup = getattr(directory, "lookup", None) or {}
    if folded and lookup.get(folded):
        return True
    compact_lookup = getattr(directory, "compact_lookup", None) or {}
    compact = compact_name(raw)
    if compact and compact_lookup.get(compact):
        return True
    return _unique_state_search_hit(directory, raw)


def _empty_probe() -> dict[str, Any]:
    return {
        "lgd_matchable": False,
        "lgd_hits": 0,
        "lgd_hit_rate": 0.0,
        "lgd_eligible": 0,
        "name_hits": {},
    }


def probe_lgd_labels(
    labels: Iterable[Any],
    *,
    directory: Any = None,
) -> dict[str, Any]:
    """Probe labels with the shared keep rule. Never raises."""
    try:
        texts = [str(v).strip() for v in (labels or []) if str(v or "").strip()]
        sample = stratified_sample(texts)
        eligible = eligible_lgd_labels(sample)
        if not eligible:
            return _empty_probe()
        if directory is None:
            from app.services.classification.lgd_matching import get_lgd_directory
            directory = get_lgd_directory()
        name_hits: dict[str, bool] = {}
        hits = 0
        for label in eligible:
            hit = lgd_name_hit(directory, label)
            name_hits[label.strip().lower()] = hit
            if hit:
                hits += 1
        rate = hits / len(eligible)
        return {
            "lgd_matchable": hits >= LGD_MIN_HITS and rate >= LGD_MIN_HIT_RATE,
            "lgd_hits": hits,
            "lgd_hit_rate": round(rate, 4),
            "lgd_eligible": len(eligible),
            "name_hits": name_hits,
        }
    except Exception as exc:
        print(f"[lgd-probe] probe failed: {exc}")
        return _empty_probe()


def probe_lgd_column_values(values: Any, *, directory: Any = None) -> dict[str, Any]:
    return probe_lgd_labels(raw_value_labels(values), directory=directory)


def lgd_probe_to_column_fields(probe: Optional[dict[str, Any]]) -> dict[str, Any]:
    data = probe or {}
    return {
        "lgd_matchable": bool(data.get("lgd_matchable")),
        "lgd_hits": int(data.get("lgd_hits") or 0),
        "lgd_hit_rate": float(data.get("lgd_hit_rate") or 0.0),
    }


def title_place_lgd_payload(names: Sequence[Any]) -> dict[str, Any]:
    """Probe extracted title-place names and return flags plus per-name hits."""
    labels = []
    seen = set()
    for raw in names or []:
        text = str(raw or "").strip()
        key = text.lower()
        if not text or key in seen:
            continue
        seen.add(key)
        labels.append(text)
    probe = probe_lgd_labels(labels)
    return {
        "title_place_names": labels,
        "title_place_name_hits": dict(probe.get("name_hits") or {}),
        "title_place_lgd": lgd_probe_to_column_fields(probe),
    }
