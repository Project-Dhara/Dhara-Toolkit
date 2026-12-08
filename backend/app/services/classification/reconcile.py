"""Value-level reconcile of stored classification lists against edited tables.

Origins (per entry, tagged at write time — never inferred from column names):

- ``workbook``: authoritative code lists from an uploaded metadata workbook.
  Table edits never add or remove entries.
- ``table``: values that came from table rows. Reconciled against the current
  values: kept (with steward code/definition) while present, dropped and
  logged once no table in the group contains them.
- ``steward``: values a steward added by hand. Never removed by reconcile;
  flagged ``in_current_data: false`` when absent from the data.
- ``legacy_unknown`` (or untagged): treated like ``steward`` — preserved and
  flagged — until the origin migration classifies them.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Dict, Iterable, List, Optional, Tuple

logger = logging.getLogger(__name__)

ORIGIN_WORKBOOK = "workbook"
ORIGIN_TABLE = "table"
ORIGIN_STEWARD = "steward"
ORIGIN_UNKNOWN = "legacy_unknown"
_PRESERVED_ORIGINS = frozenset({ORIGIN_STEWARD, ORIGIN_UNKNOWN})


def value_key(value: Any) -> str:
    """Case-folded, whitespace-collapsed match key for a classification value."""
    return " ".join(str(value or "").split()).casefold()


def _col_key(name: Any) -> str:
    return re.sub(r"[\s_\-./]+", "", str(name or "").lower())


def _entry_value(entry: Any) -> str:
    if isinstance(entry, dict):
        v = entry.get("value")
        if v in (None, ""):
            v = entry.get("code")
        return str(v or "").strip()
    return str(entry or "").strip()


def entry_origin(entry: Any) -> str:
    if isinstance(entry, dict):
        origin = str(entry.get("origin") or "").strip()
        if origin in (ORIGIN_WORKBOOK, ORIGIN_TABLE, ORIGIN_STEWARD, ORIGIN_UNKNOWN):
            return origin
    return ORIGIN_UNKNOWN


def _as_entry(entry: Any) -> Dict[str, Any]:
    if isinstance(entry, dict):
        return dict(entry)
    return {"code": "", "value": str(entry or "").strip(), "definition": None}


def tag_origin(entries: Iterable[Any], origin: str) -> List[Dict[str, Any]]:
    """Tag untagged entries with ``origin``; existing tags are never overwritten."""
    out = []
    for e in entries or []:
        entry = _as_entry(e)
        if not str(entry.get("origin") or "").strip():
            entry["origin"] = origin
        out.append(entry)
    return out


def _is_workbook_list(entries: Iterable[Any]) -> bool:
    return any(entry_origin(e) == ORIGIN_WORKBOOK for e in entries or [])


def reconcile_classification_column(
    column: str,
    current_values: Iterable[Any],
    stored_entries: Optional[Iterable[Any]],
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Reconcile one table-derived column. Returns ``(entries, reconcile_log)``.

    ``current_values`` is the group-wide union of the column's current values.
    """
    current: List[str] = []
    seen = set()
    for v in current_values or []:
        text = _entry_value(v)
        key = value_key(text)
        if not key or key in seen:
            continue
        seen.add(key)
        current.append(text)

    stored_by_key: Dict[str, Dict[str, Any]] = {}
    stored_order: List[str] = []
    for e in stored_entries or []:
        entry = _as_entry(e)
        key = value_key(_entry_value(entry))
        if not key or key in stored_by_key:
            continue
        stored_by_key[key] = entry
        stored_order.append(key)

    out: List[Dict[str, Any]] = []
    log: List[Dict[str, Any]] = []
    for text in current:
        key = value_key(text)
        prior = stored_by_key.get(key)
        if prior is None:
            out.append({"code": "", "value": text, "definition": None, "origin": ORIGIN_TABLE})
            continue
        entry = dict(prior)
        origin = entry_origin(prior)
        if origin == ORIGIN_UNKNOWN:
            # Present in the data → table-derived (evidence, not column name).
            origin = ORIGIN_TABLE
        entry["origin"] = origin
        if origin == ORIGIN_STEWARD:
            entry["in_current_data"] = True
        else:
            entry.pop("in_current_data", None)
        out.append(entry)

    for key in stored_order:
        if key in seen:
            continue
        prior = stored_by_key[key]
        origin = entry_origin(prior)
        if origin in _PRESERVED_ORIGINS:
            entry = dict(prior)
            entry["origin"] = origin
            entry["in_current_data"] = False
            out.append(entry)
            continue
        log.append({
            "column": column,
            "value": _entry_value(prior),
            "code": prior.get("code") or "",
            "action": "dropped",
        })
    return out, log


def reconcile_classifications(
    table_derived: Dict[str, Any],
    stored: Optional[Dict[str, Any]],
    workbook: Optional[Dict[str, Any]] = None,
) -> Tuple[Dict[str, List[Dict[str, Any]]], List[Dict[str, Any]]]:
    """Rebuild a group's classification lists after table edits.

    - Workbook lists (this push, or stored with ``origin=workbook``) are kept
      exactly; table edits never change them.
    - Table-derived columns are reconciled value by value against stored entries.
    - Stored columns absent from the data keep only preserved-origin entries.
    """
    stored = stored or {}
    workbook = workbook or {}
    out: Dict[str, List[Dict[str, Any]]] = {}
    log: List[Dict[str, Any]] = []

    for name, entries in workbook.items():
        if entries:
            out[str(name)] = tag_origin(entries, ORIGIN_WORKBOOK)

    stored_by_col = {_col_key(n): (str(n), v) for n, v in stored.items()}
    used_stored = set()
    taken = {_col_key(n) for n in out}

    for name, entries in (table_derived or {}).items():
        key = _col_key(name)
        if key in taken:
            if key in stored_by_col:
                used_stored.add(key)
            continue
        prior_name, prior = stored_by_col.get(key, (None, None))
        if prior_name is not None:
            used_stored.add(key)
        if prior is not None and _is_workbook_list(prior):
            out[prior_name] = [_as_entry(e) for e in prior]
            taken.add(key)
            continue
        merged, col_log = reconcile_classification_column(str(name), entries, prior)
        if merged:
            out[str(name)] = merged
            taken.add(key)
        log.extend(col_log)

    for key, (name, prior) in stored_by_col.items():
        if key in used_stored or key in taken:
            continue
        if _is_workbook_list(prior):
            out[name] = [_as_entry(e) for e in prior or []]
            continue
        kept, col_log = reconcile_classification_column(name, [], prior)
        if kept:
            out[name] = kept
        log.extend(col_log)
    return out, log


def carry_origin_on_save(
    stored_entries: Optional[Iterable[Any]],
    incoming: Iterable[Any],
    data_values: Optional[Iterable[Any]] = None,
) -> List[Any]:
    """Classify saves keep each value's origin; values the steward added are ``steward``.

    ``data_values`` are the column's values in the linked datasets, used when
    no list was stored (Classify then showed a list rebuilt from the data):
    values found there are ``table``.
    """
    stored_list = list(stored_entries or [])
    by_key = {
        value_key(_entry_value(e)): e for e in stored_list if value_key(_entry_value(e))
    }
    data_keys = (
        {value_key(_entry_value(v)) for v in data_values} - {""}
        if data_values is not None
        else None
    )
    out = []
    for e in incoming or []:
        if not isinstance(e, dict) or str(e.get("origin") or "").strip():
            out.append(e)
            continue
        key = value_key(_entry_value(e))
        prior = by_key.get(key)
        entry = dict(e)
        if prior is not None:
            prior_origin = prior.get("origin") if isinstance(prior, dict) else None
            if prior_origin:
                entry["origin"] = prior_origin
        if not entry.get("origin"):
            if key and data_keys is not None and key in data_keys:
                entry["origin"] = ORIGIN_TABLE
            elif key and prior is None and (stored_list or data_keys is not None):
                entry["origin"] = ORIGIN_STEWARD
        out.append(entry)
    return out
