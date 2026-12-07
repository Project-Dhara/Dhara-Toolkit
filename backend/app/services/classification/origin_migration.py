"""One-time, idempotent tagging of ``origin`` on stored classification entries.

Origin is decided per entry from evidence, never from column names:

1. ``workbook``: the value is in the re-derived workbook list for that column
   (parsed from the archived metadata workbook with ``parse_classifications``).
2. ``table``: otherwise, the value is present in the group's current table data.
3. ``legacy_unknown``: everything else (including groups whose workbook source
   cannot be found or parsed). Preserved by reconcile, never auto-removed.

Existing tags are never overwritten, so re-running is a no-op. A dry run
returns the same report without writing.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Any, Callable, Dict, Iterable, List, Optional, Set

from sqlalchemy import text

from app.services.classification.reconcile import (
    ORIGIN_TABLE,
    ORIGIN_UNKNOWN,
    ORIGIN_WORKBOOK,
    value_key,
)

logger = logging.getLogger(__name__)


def _col_key(name: Any) -> str:
    return re.sub(r"[\s_\-./]+", "", str(name or "").lower())


def _entry_value(entry: Any) -> str:
    if isinstance(entry, dict):
        v = entry.get("value")
        if v in (None, ""):
            v = entry.get("code")
        return str(v or "")
    return str(entry or "")


def tag_group_origins(
    classifications: Dict[str, Any],
    workbook_lists: Optional[Dict[str, Iterable[Any]]],
    data_values: Dict[str, Set[str]],
) -> tuple[Dict[str, List[Any]], Dict[str, Any]]:
    """Return ``(tagged_classifications, report)`` for one group.

    ``workbook_lists`` is None when the workbook source is unavailable.
    ``data_values`` maps column name → set of ``value_key`` values in the data.
    """
    wb_keys: Dict[str, Set[str]] = {}
    for name, entries in (workbook_lists or {}).items():
        wb_keys[_col_key(name)] = {value_key(_entry_value(e)) for e in entries or []}
    data_keys: Dict[str, Set[str]] = {}
    for name, values in (data_values or {}).items():
        data_keys.setdefault(_col_key(name), set()).update(values)

    counts = {ORIGIN_WORKBOOK: 0, ORIGIN_TABLE: 0, ORIGIN_UNKNOWN: 0, "already_tagged": 0}
    unknown: List[Dict[str, Any]] = []
    out: Dict[str, List[Any]] = {}
    changed = False
    for name, entries in (classifications or {}).items():
        ck = _col_key(name)
        col_wb = wb_keys.get(ck, set())
        col_data = data_keys.get(ck, set())
        new_entries = []
        for e in entries or []:
            if not isinstance(e, dict):
                e = {"code": "", "value": str(e or ""), "definition": None}
                changed = True
            if str(e.get("origin") or "").strip():
                counts["already_tagged"] += 1
                new_entries.append(e)
                continue
            key = value_key(_entry_value(e))
            if key and key in col_wb:
                origin = ORIGIN_WORKBOOK
            elif key and key in col_data:
                origin = ORIGIN_TABLE
            else:
                origin = ORIGIN_UNKNOWN
                unknown.append({"column": str(name), "value": _entry_value(e), "code": e.get("code") or ""})
            counts[origin] += 1
            tagged = dict(e)
            tagged["origin"] = origin
            new_entries.append(tagged)
            changed = True
        out[str(name)] = new_entries
    report = {
        "counts": counts,
        "legacy_unknown": unknown,
        "workbook_source": workbook_lists is not None,
        "changed": changed,
    }
    return out, report


def load_workbook_lists_from_archive(filename: Optional[str]) -> Optional[Dict[str, list]]:
    """Re-derive workbook classification lists from the archived upload, if present."""
    if not filename:
        return None
    try:
        from app.storage.upload_archive import archive_root, safe_upload_basename
        from app.services.metadata.metadata_excel import parse_metadata_workbook

        path = archive_root(filename) / safe_upload_basename(filename)
        if not Path(path).is_file():
            return None
        parsed = parse_metadata_workbook(Path(path).read_bytes(), str(filename))
        return parsed.get("classifications") or {}
    except Exception:
        logger.exception("Could not re-derive workbook lists from %s", filename)
        return None


def _load_json(value: Any) -> Any:
    if isinstance(value, str):
        try:
            return json.loads(value)
        except Exception:
            return None
    return value


def _group_data_values(session, metadata_id: str) -> Dict[str, Set[str]]:
    """Column → value keys present in the group's current datasets."""
    out: Dict[str, Set[str]] = {}
    data_rows = session.execute(
        text(
            "SELECT r.row_data FROM dataset_rows r "
            "JOIN datasets d ON d.dataset_id = r.dataset_id "
            "WHERE d.metadata_id = :mid"
        ),
        {"mid": metadata_id},
    ).fetchall()
    for (row_data,) in data_rows:
        row = _load_json(row_data)
        if not isinstance(row, dict):
            continue
        for col, val in row.items():
            key = value_key(val)
            if key:
                out.setdefault(str(col), set()).add(key)
    return out


def run_origin_migration(
    session,
    *,
    dry_run: bool = True,
    workbook_loader: Callable[[Optional[str]], Optional[Dict[str, list]]] = load_workbook_lists_from_archive,
    data_loader: Callable[[Any, str], Dict[str, Set[str]]] = _group_data_values,
) -> Dict[str, Any]:
    """Tag origins on every ``metadata_groups.classifications``; returns the report."""
    groups = session.execute(
        text("SELECT metadata_id, metadata_excel, classifications FROM metadata_groups")
    ).fetchall()
    report: Dict[str, Any] = {"dry_run": dry_run, "groups": {}}
    for mid, excel, cls in groups:
        cls = _load_json(cls) or {}
        if not isinstance(cls, dict) or not cls:
            continue
        tagged, group_report = tag_group_origins(
            cls, workbook_loader(excel), data_loader(session, str(mid))
        )
        report["groups"][str(mid)] = group_report
        if group_report["changed"] and not dry_run:
            session.execute(
                text(
                    "UPDATE metadata_groups SET classifications = CAST(:cls AS jsonb) "
                    "WHERE metadata_id = :mid"
                ),
                {"cls": json.dumps(tagged), "mid": mid},
            )
    return report
