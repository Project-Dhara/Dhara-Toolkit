"""Optional JSONL + CSV dump of Suggest NCO/NIC match payloads (codes + scores).

Off by default. Enable with ``DHARA_DUMP_NCO_MATCHES=1``. Never raises into
the match path; failures are logged at debug only. Does not alter match
results or API response bodies (private ``_dump_suggestions`` is stripped).

Each Suggest run writes a new pair of files keyed by the active standard and
a UTC timestamp (``suggestions_nco_2015_<stamp>.*``,
``suggestions_nic_2008_<stamp>.*``, ``suggestions_nic_2025_<stamp>.*``).
Earlier runs are left in place.
"""

from __future__ import annotations

import csv
import json
import logging
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Mapping, MutableMapping, Optional

from app.services.classification.match_signal_export import SIGNAL_CSV_FIELDS

logger = logging.getLogger(__name__)

_DUMP_KEY = "_dump_suggestions"
_TOP_N = 10
_SAFE_KEY = re.compile(r"[^a-zA-Z0-9._-]+")

_CSV_FIELDS = (
    "ts",
    "source",
    "job_id",
    "standard_id",
    "standard_key",
    "column",
    "source_value",
    "rank",
    "code",
    "title",
    "level",
    "score",
    *SIGNAL_CSV_FIELDS,
    "primary_code",
    "primary_score",
    "confidence",
    "status",
    "auto_fill",
    "retrieval_mode",
    "retrieval_reason",
    "retrieval_ablation",
)


def _ablation_dump_dir(base: Path) -> Path:
    """Nest under ``ablation/{mode}/`` when NIC retrieval ablation is active."""
    try:
        from app.services.classification.nic_retrieval_ablation import (
            ablation_active_for_matching,
            effective_retrieval_ablation,
        )

        if ablation_active_for_matching():
            return base / "ablation" / effective_retrieval_ablation()
    except Exception:
        pass
    return base


def _enabled() -> bool:
    return (os.environ.get("DHARA_DUMP_NCO_MATCHES") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _resolve_standard_key(standard_key: Any = None) -> str:
    """Prefer explicit key, else active matcher config (set by load_standard_for_matching)."""
    if standard_key is not None and str(standard_key).strip():
        raw = str(standard_key).strip()
    else:
        try:
            from app.services.classification.nco_matching import get_active_config

            raw = str(getattr(get_active_config(), "id", "") or "").strip()
        except Exception:
            raw = ""
    if not raw:
        raw = "unknown"
    safe = _SAFE_KEY.sub("_", raw).strip("._-") or "unknown"
    return safe.lower()


def _dump_dir() -> Path:
    root = (os.environ.get("DHARA_DATA_DIR") or "").strip() or str(Path.cwd() / "data")
    return Path(root) / "nco_suggest_dumps"


def _unique_dump_path(directory: Path, stem: str, suffix: str) -> Path:
    """A new file each call. Same stem+stamp collision gets ``_2``, ``_3``, …"""
    directory.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    candidate = directory / f"{stem}_{stamp}{suffix}"
    n = 2
    while candidate.exists():
        candidate = directory / f"{stem}_{stamp}_{n}{suffix}"
        n += 1
    return candidate


def _jsonl_path(standard_key: str) -> Path:
    """New per-run JSONL path (NCO/NIC never share a file).

    ``DHARA_DUMP_NCO_MATCHES_PATH`` if set is treated as a directory when it has
    no suffix, otherwise as a filename stem under that file's parent.
    """
    explicit = (os.environ.get("DHARA_DUMP_NCO_MATCHES_PATH") or "").strip()
    if explicit:
        p = Path(explicit)
        if p.suffix:
            return _unique_dump_path(
                _ablation_dump_dir(p.parent),
                f"{p.stem}_{standard_key}",
                p.suffix,
            )
        return _unique_dump_path(
            _ablation_dump_dir(p),
            f"suggestions_{standard_key}",
            ".jsonl",
        )
    return _unique_dump_path(
        _ablation_dump_dir(_dump_dir()),
        f"suggestions_{standard_key}",
        ".jsonl",
    )


def _csv_path(jsonl: Path, standard_key: str) -> Path:
    """CSV sibling of this run's JSONL (same stamp), unless an explicit CSV dir is set."""
    explicit = (os.environ.get("DHARA_DUMP_NCO_MATCHES_CSV_PATH") or "").strip()
    if explicit:
        p = Path(explicit)
        # Keep the JSONL stamp so the pair stays together.
        stamp = jsonl.stem[len(f"suggestions_{standard_key}_"):] if jsonl.stem.startswith(
            f"suggestions_{standard_key}_"
        ) else jsonl.stem
        if p.suffix:
            parent = p.parent
            stem = f"{p.stem}_{standard_key}_{stamp}" if stamp else f"{p.stem}_{standard_key}"
            parent.mkdir(parents=True, exist_ok=True)
            return parent / f"{stem}{p.suffix}"
        p.mkdir(parents=True, exist_ok=True)
        return p / f"{jsonl.stem}.csv"
    return jsonl.with_suffix(".csv")


def _pick_scores(obj: Mapping[str, Any] | None) -> dict[str, Any]:
    if not obj:
        return {}
    out: dict[str, Any] = {}
    for key in ("rank", "code", "title", "level", "score", "confidence_score", "confidence", "status"):
        if key in obj and obj[key] is not None:
            out[key] = obj[key]
    # Optional signal columns when present on dump suggestions (observability only).
    for key in SIGNAL_CSV_FIELDS:
        if key in obj and obj[key] is not None and obj[key] != "":
            out[key] = obj[key]
    return out


def _slim_list(items: Any) -> list[dict[str, Any]]:
    if not isinstance(items, list):
        return []
    slim: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, Mapping):
            row = _pick_scores(item)
            if row.get("code") is not None or row.get("title") is not None:
                slim.append(row)
    return slim


def _column_from_context(context: Any) -> Optional[str]:
    if not isinstance(context, Mapping):
        return None
    for key in ("column", "column_name", "source_name", "header", "name"):
        val = context.get(key)
        if val is not None and str(val).strip():
            return str(val).strip()
    return None


def _top_suggestions(match: Mapping[str, Any] | None) -> list[dict[str, Any]]:
    """Prefer private dump shortlist (up to 10); else candidates/alternatives."""
    if not match:
        return []
    dump = match.get(_DUMP_KEY)
    if isinstance(dump, list) and dump:
        out = []
        for i, item in enumerate(dump[:_TOP_N], start=1):
            if not isinstance(item, Mapping):
                continue
            row = _pick_scores(item)
            if not row.get("code"):
                continue
            row["rank"] = int(item.get("rank") or i)
            out.append(row)
        return out
    picks: list[dict[str, Any]] = []
    seen: set[str] = set()

    def push(item: Mapping[str, Any] | None) -> None:
        if not item or len(picks) >= _TOP_N:
            return
        code = str(item.get("code") or "").strip()
        if not code or code in seen:
            return
        seen.add(code)
        row = _pick_scores(item)
        row["code"] = code
        row["rank"] = len(picks) + 1
        picks.append(row)

    if match.get("code"):
        push({
            "code": match.get("code"),
            "title": match.get("title") or match.get("occupation_title"),
            "level": match.get("level"),
            "score": match.get("score") if match.get("score") is not None else match.get("confidence_score"),
        })
    for item in match.get("candidates") or []:
        if isinstance(item, Mapping):
            push(item)
    for item in match.get("alternatives") or []:
        if isinstance(item, Mapping):
            push(item)
    return picks


def strip_dump_fields(matches: Mapping[str, Any] | None) -> None:
    """Remove private dump-only keys so API/UI payloads stay unchanged."""
    if not matches or not isinstance(matches, Mapping):
        return
    for match in matches.values():
        if isinstance(match, MutableMapping):
            match.pop(_DUMP_KEY, None)


def maybe_dump_match_suggestions(
    matches: Mapping[str, Any] | None,
    *,
    standard_id: Any = None,
    standard_key: Any = None,
    context: Any = None,
    job_id: Any = None,
    source: str = "match",
    retrieval_mode: str | None = None,
    retrieval_reason: str | None = None,
) -> Optional[Path]:
    """Write a new JSONL + CSV pair when dumping is enabled; always strip private keys.

    Each call creates new files (does not append). NCO and NIC never share a file.
    Returns the JSONL path written, or ``None`` when disabled / nothing to write.
    """
    if not matches or not isinstance(matches, Mapping):
        return None
    if not _enabled():
        strip_dump_fields(matches)
        return None
    written: Optional[Path] = None
    try:
        from app.services.classification.nic_retrieval_ablation import (
            ablation_active_for_matching,
            effective_retrieval_ablation,
        )

        retrieval_ablation = (
            effective_retrieval_ablation()
            if ablation_active_for_matching()
            else None
        )
        key = _resolve_standard_key(standard_key)
        jsonl = _jsonl_path(key)
        csv_path = _csv_path(jsonl, key)
        csv_path.parent.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(timezone.utc).isoformat()
        column = _column_from_context(context)
        json_lines: list[str] = []
        csv_rows: list[dict[str, Any]] = []
        for source_value, match in matches.items():
            m = match if isinstance(match, Mapping) else {}
            suggestions = _top_suggestions(m)
            record = {
                "ts": ts,
                "source": source,
                "job_id": str(job_id) if job_id is not None else None,
                "standard_id": standard_id,
                "standard_key": key,
                "column": column,
                "source_value": source_value,
                "code": m.get("code") if m else None,
                "title": m.get("title") or (m.get("occupation_title") if m else None),
                "level": m.get("level") if m else None,
                "score": m.get("score") if m else None,
                "confidence_score": m.get("confidence_score") if m else None,
                "confidence": m.get("confidence") if m else None,
                "status": m.get("status") if m else None,
                "auto_fill": m.get("auto_fill") if m else None,
                "matching_method": m.get("matching_method") if m else None,
                "suggestions": suggestions,
                "candidates": _slim_list(m.get("candidates") if m else None),
                "alternatives": _slim_list(m.get("alternatives") if m else None),
                "retrieval_mode": retrieval_mode,
                "retrieval_reason": retrieval_reason,
                "retrieval_ablation": retrieval_ablation,
            }
            json_lines.append(json.dumps(record, ensure_ascii=False, default=str))
            primary_code = record["code"]
            primary_score = record["score"]
            base_csv = {
                "ts": ts,
                "source": source,
                "job_id": str(job_id) if job_id is not None else "",
                "standard_id": standard_id if standard_id is not None else "",
                "standard_key": key,
                "column": column or "",
                "source_value": source_value,
                "primary_code": primary_code or "",
                "primary_score": primary_score if primary_score is not None else "",
                "confidence": record["confidence"] or "",
                "status": record["status"] or "",
                "auto_fill": record["auto_fill"] if record["auto_fill"] is not None else "",
                "retrieval_mode": retrieval_mode or "",
                "retrieval_reason": retrieval_reason or "",
                "retrieval_ablation": retrieval_ablation or "",
            }
            if suggestions:
                for sug in suggestions:
                    row = {
                        **base_csv,
                        "rank": sug.get("rank"),
                        "code": sug.get("code") or "",
                        "title": sug.get("title") or "",
                        "level": sug.get("level") or "",
                        "score": sug.get("score") if sug.get("score") is not None else "",
                    }
                    for key in SIGNAL_CSV_FIELDS:
                        row[key] = sug.get(key, "")
                    csv_rows.append(row)
            else:
                empty = {
                    **base_csv,
                    "rank": "",
                    "code": "",
                    "title": "",
                    "level": "",
                    "score": "",
                }
                for key in SIGNAL_CSV_FIELDS:
                    empty[key] = ""
                csv_rows.append(empty)
        if not json_lines:
            return None
        with jsonl.open("w", encoding="utf-8") as fh:
            fh.write("\n".join(json_lines) + "\n")
        with csv_path.open("w", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=_CSV_FIELDS)
            writer.writeheader()
            writer.writerows(csv_rows)
        logger.info(
            "Wrote %s Suggest match dump label(s) (%s suggestion row(s)) [%s] to %s and %s",
            len(json_lines),
            len(csv_rows),
            key,
            jsonl,
            csv_path,
        )
        written = jsonl
        return written
    except Exception:
        logger.debug("Suggest match dump failed", exc_info=True)
        return None
    finally:
        strip_dump_fields(matches)
