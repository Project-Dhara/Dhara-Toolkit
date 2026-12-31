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
from app.services.classification.lgd_directory import compact_name, normalize_name, strip_list_number
from app.services.classification.residual_profiles import (
    CLASSIFY_AGGREGATE_LABELS,
    normalize_for_residual,
)

LGD_MIN_HITS = 2
LGD_MIN_HIT_RATE = 0.3
LGD_ABBREV_MIN_DISTINCT = 4
LGD_ABBREV_MIN_COVERAGE = 0.85
_DIGIT_INDEX_RE = re.compile(r"^[\s.\-_/()]*\d+[\s.\-_/()]*$")

# Residual null-ish labels excluded from abbrev-coverage denominator only
# (not from shared eligible_lgd_labels / place-name probe).
_ABBREV_RESIDUAL_NULLS = frozenset({
    "na",
    "n a",
    "not applicable",
    "not available",
    "not known",
    "not stated",
    "not reported",
    "not specified",
    "unknown",
    "null",
    "none",
})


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


def is_lgd_abbrev_residual_null(text: str) -> bool:
    """True for NA / not-applicable style labels (abbrev coverage only)."""
    norm = normalize_for_residual(text)
    if not norm:
        return False
    return norm in _ABBREV_RESIDUAL_NULLS


def labels_for_abbrev_coverage(sample: Sequence[str]) -> list[str]:
    """Eligible labels for abbrev coverage; drops aggregates, digits, residual nulls."""
    return [
        label for label in sample
        if not is_lgd_aggregate_label(label)
        and not is_digit_or_index_label(label)
        and not is_lgd_abbrev_residual_null(label)
    ]


def _label_is_state_abbrev(label: str, abbrev_set: set[str]) -> bool:
    compact = compact_name(label)
    if compact and compact in abbrev_set:
        return True
    folded = normalize_name(label)
    return bool(folded and folded in abbrev_set)


def state_abbrev_column_ok(labels: Iterable[Any]) -> bool:
    """True when a value batch looks like a state/UT abbreviation column.

    Shared by probe (lgd_matchable) and match_lgd_values (abbrev-first gate).
    Residual nulls are excluded here only — place-name eligible is unchanged.
    """
    from app.services.classification.lgd_aliases import (
        ENABLE_STATE_ABBREV_ALIASES,
        state_abbrev_token_set,
    )

    if not ENABLE_STATE_ABBREV_ALIASES:
        return False
    texts = [str(v).strip() for v in (labels or []) if str(v or "").strip()]
    if not texts:
        return False
    sample = stratified_sample(texts)
    coverage_labels = labels_for_abbrev_coverage(sample)
    if not coverage_labels:
        return False
    abbrev_set = state_abbrev_token_set()
    if not abbrev_set:
        return False
    abbrev_keys: set[str] = set()
    abbrev_count = 0
    for label in coverage_labels:
        if not _label_is_state_abbrev(label, abbrev_set):
            continue
        abbrev_count += 1
        key = compact_name(label) or normalize_name(label)
        if key:
            abbrev_keys.add(key)
    coverage = abbrev_count / len(coverage_labels)
    return (
        len(abbrev_keys) >= LGD_ABBREV_MIN_DISTINCT
        and coverage >= LGD_ABBREV_MIN_COVERAGE
    )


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
    A label with a list number ("10. Jammu & Kashmir") that misses is tried
    once more without it, so it counts exactly as the bare name would.
    """
    raw = str(label or "").strip()
    if not raw or directory is None:
        return False
    if _lgd_name_hit_as_written(directory, raw):
        return True
    bare = strip_list_number(raw)
    return bool(bare) and _lgd_name_hit_as_written(directory, bare)


def _lgd_name_hit_as_written(directory: Any, raw: str) -> bool:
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
        "lgd_abbrev_matchable": False,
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
        place_matchable = hits >= LGD_MIN_HITS and rate >= LGD_MIN_HIT_RATE
        abbrev_matchable = state_abbrev_column_ok(texts)
        return {
            "lgd_matchable": place_matchable or abbrev_matchable,
            "lgd_hits": hits,
            "lgd_hit_rate": round(rate, 4),
            "lgd_eligible": len(eligible),
            "name_hits": name_hits,
            "lgd_abbrev_matchable": abbrev_matchable,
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
