"""Read-only reference code lists bundled with the backend (shown in Settings).

NCO 2015 lives in Postgres as a selectable classification standard. The LGD
(Local Government Directory) codes are different: matching reads the bundled
per-state files (``backend/data/lgd/states/``) directly and needs no selection, so they are reported
here as pre-configured, read-only entries and never touch ``classification_standards``.
"""
from __future__ import annotations

import json
import logging
import threading
from pathlib import Path
from typing import Any

from app.services.classification.lgd_directory import humanize, lgd_state_files
from app.services.classification.lgd_state_files import (
    lgd_data_version,
    state_summaries,
)

logger = logging.getLogger(__name__)

_cache_lock = threading.Lock()
_cache: dict[str, Any] = {"key": None, "value": None}


def _plural(label: str, count: int) -> str:
    label = label.lower()
    if count == 1:
        return f"{count} {label}"
    if label.endswith("y") and not label.endswith(("ay", "ey", "oy", "uy")):
        return f"{count} {label[:-1]}ies"
    return f"{count} {label}s"


def _count_entities(root: Any) -> dict[str, int]:
    """Count nodes by ``entity_type`` in first-seen order (state, district, ...)."""
    counts: dict[str, int] = {}
    stack = [root]
    order: list[Any] = []
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            order.append(node)
            stack.extend(reversed([v for v in node.values() if isinstance(v, (dict, list))]))
        elif isinstance(node, list):
            stack.extend(reversed(node))
    for node in order:
        entity_type = node.get("entity_type")
        if isinstance(entity_type, str) and entity_type:
            counts[entity_type] = counts.get(entity_type, 0) + 1
    return counts


def _load_lgd_reference(files: list[tuple[Path, dict]]) -> dict | None:
    counts: dict[str, int] = {}
    for _path, data in files:
        for entity_type, count in _count_entities(data).items():
            counts[entity_type] = counts.get(entity_type, 0) + count
    total = sum(counts.values())
    if total <= 0:
        return None
    states = state_summaries(files)
    return {
        "id": "lgd",
        "kind": "lgd",
        "name": "LGD codes",
        "description": "Pre-configured from backend",
        "original_filename": None,
        "row_count": total,
        "uploaded_by": "system",
        "summary": " · ".join(_plural(humanize(t), n) for t, n in counts.items()),
        "breakdown": counts,
        # States with a detailed tree; every other State / UT is matchable at state level only.
        "states": states,
        "data_version": lgd_data_version(),
    }


def list_reference_standards() -> list[dict]:
    """Bundled read-only code lists (currently LGD). Empty if no LGD data is bundled."""
    try:
        files = lgd_state_files()
    except FileNotFoundError:
        return []
    try:
        key = lgd_data_version([path for path, _ in files])
        with _cache_lock:
            if _cache["key"] == key:
                return list(_cache["value"])
        entry = _load_lgd_reference(files)
        value = [entry] if entry else []
        with _cache_lock:
            _cache["key"], _cache["value"] = key, value
        return list(value)
    except Exception:  # never break the Settings list because reference data is unreadable
        logger.exception("could not read bundled LGD reference data")
        return []
