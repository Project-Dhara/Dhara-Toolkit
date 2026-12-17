"""NIC-only Suggest chip filtering by per-level score floors.

NCO callers must not use this module for Suggest shortlists — keep
``_mixed_alternatives`` + ``_REVIEW_ALT_LIMIT`` instead.
"""

from __future__ import annotations

import os
from typing import Any, Mapping, Optional, Sequence

_DEFAULT_MAX_CANDIDATES = 5
_DEFAULT_SCORE_FLOOR = 0.42
_LINEAGE_TOP_N = 10


def _env_int(name: str, default: int) -> int:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return max(1, int(raw))
    except ValueError:
        return default


def _env_float(name: str, default: float) -> float:
    raw = (os.environ.get(name) or "").strip()
    if not raw:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def suggest_max_candidates() -> int:
    """NIC Suggest chip cap (ignored when NCO is active)."""
    return _env_int("DHARA_SUGGEST_MAX_CANDIDATES", _DEFAULT_MAX_CANDIDATES)


def suggest_score_floor() -> float:
    """Global NIC Suggest floor combined with per-level ``level_suggest``."""
    return _env_float("DHARA_SUGGEST_SCORE_FLOOR", _DEFAULT_SCORE_FLOOR)


def suggest_min_score(canonical_level: str, *, config: Any = None) -> Optional[float]:
    """Per-level NIC Suggest floor, or None if missing / empty table."""
    if config is None:
        try:
            from app.services.classification.nco_matching import get_active_config

            config = get_active_config()
        except Exception:
            return None
    table = getattr(config, "level_suggest", None) or {}
    if not isinstance(table, Mapping):
        return None
    key = str(canonical_level or "").strip().lower()
    if not key or key not in table:
        return None
    try:
        return float(table[key])
    except (TypeError, ValueError):
        return None


def _item_code(item: Mapping[str, Any]) -> str:
    code = item.get("code") or item.get("nco_code")
    if not code and isinstance(item.get("doc"), Mapping):
        doc = item["doc"]
        code = doc.get("code") or doc.get("nco_code")
    return str(code or "").strip()


def _item_level(item: Mapping[str, Any]) -> str:
    level = item.get("level")
    if not level and isinstance(item.get("doc"), Mapping):
        level = item["doc"].get("level")
    return str(level or "").strip().lower()


def _item_title(item: Mapping[str, Any]) -> str:
    title = item.get("title") or item.get("occupation_title")
    if not title and isinstance(item.get("doc"), Mapping):
        title = item["doc"].get("title")
    return str(title or "")


def _item_score(item: Mapping[str, Any]) -> float:
    score = item.get("score")
    if score is None:
        score = item.get("confidence_score")
    try:
        return float(score) if score is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def _item_row(item: Mapping[str, Any]) -> Mapping[str, Any]:
    doc = item.get("doc")
    if isinstance(doc, Mapping):
        row = doc.get("row")
        if isinstance(row, Mapping):
            return row
    return {}


def _shape_pick(item: Mapping[str, Any]) -> dict:
    row = _item_row(item)
    return {
        "level": _item_level(item) or item.get("level"),
        "code": _item_code(item),
        "title": _item_title(item),
        "score": round(_item_score(item), 3),
        "family_code": item.get("family_code", row.get("family_code")),
        "family_title": item.get("family_title", row.get("family_title")),
        "group_code": item.get("group_code", row.get("group_code")),
        "group_title": item.get("group_title", row.get("group_title")),
        "subdivision_code": item.get("subdivision_code", row.get("subdivision_code")),
        "subdivision_title": item.get("subdivision_title", row.get("subdivision_title")),
        "division_code": item.get("division_code", row.get("division_code")),
        "division_title": item.get("division_title", row.get("division_title")),
    }


def _passes_runner_up_floor(item: Mapping[str, Any], *, config: Any) -> bool:
    """True when a non-primary NIC candidate clears section + level floors."""
    from app.services.classification.nic_scoring import nic_is_section_node
    from app.services.classification.nco_matching import _canonical_level_for_standard

    if nic_is_section_node(item):
        return False
    code = _item_code(item)
    level = _item_level(item)
    if not code or not level:
        return False
    canonical = _canonical_level_for_standard(config, level, code=code)
    if canonical == "section":
        return False
    min_score = suggest_min_score(canonical, config=config)
    if min_score is None:
        return False
    effective = max(min_score, suggest_score_floor())
    return _item_score(item) >= effective


def _floor_sorted_lineage_members(
    members: Sequence[Mapping[str, Any]],
    *,
    config: Any,
    exclude_codes: set[str] | None = None,
) -> list[Mapping[str, Any]]:
    skip = exclude_codes or set()
    runners = [
        it for it in members
        if _item_code(it)
        and _item_code(it) not in skip
        and _passes_runner_up_floor(it, config=config)
    ]
    runners.sort(key=_item_score, reverse=True)
    return runners


def _lineage_members_around_primary(
    primary: Mapping[str, Any],
    top10: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Parent of primary + that parent's descendants in top-10 (excl. primary)."""
    from app.services.classification.nic_scoring import (
        nic_is_hierarchy_ancestor,
        nic_level_depth,
    )

    pcode = _item_code(primary)
    if not pcode or not top10:
        return []

    ancestors = [
        it for it in top10
        if _item_code(it) != pcode and nic_is_hierarchy_ancestor(it, primary)
    ]
    if ancestors:
        # Deepest ancestor in top-10 = closest parent present.
        lineage_root = max(
            ancestors,
            key=lambda it: nic_level_depth(_item_level(it), _item_code(it)),
        )
        members = [lineage_root]
        root_code = _item_code(lineage_root)
        for it in top10:
            code = _item_code(it)
            if not code or code == pcode or code == root_code:
                continue
            if nic_is_hierarchy_ancestor(lineage_root, it):
                members.append(it)
        return members

    # Primary is the parent: its descendants in top-10.
    return [
        it for it in top10
        if _item_code(it) != pcode and nic_is_hierarchy_ancestor(primary, it)
    ]


def _lineage_cluster_in_items(
    items: Sequence[Mapping[str, Any]],
) -> list[Mapping[str, Any]]:
    """Best parent+descendants cluster inside ``items`` (no primary required).

    Prefers the highest-scoring parent that has ≥1 descendant in the set;
    ties break toward the deeper parent. Empty when no such pair exists.
    """
    from app.services.classification.nic_scoring import (
        nic_is_hierarchy_ancestor,
        nic_level_depth,
    )

    seq = [it for it in items if _item_code(it)]
    if len(seq) < 2:
        return []

    parent_candidates: list[Mapping[str, Any]] = []
    for cand in seq:
        if any(
            nic_is_hierarchy_ancestor(cand, other)
            for other in seq
            if _item_code(other) != _item_code(cand)
        ):
            parent_candidates.append(cand)
    if not parent_candidates:
        return []

    lineage_root = max(
        parent_candidates,
        key=lambda it: (
            _item_score(it),
            nic_level_depth(_item_level(it), _item_code(it)),
        ),
    )
    root_code = _item_code(lineage_root)
    members = [lineage_root]
    for it in seq:
        code = _item_code(it)
        if not code or code == root_code:
            continue
        if nic_is_hierarchy_ancestor(lineage_root, it):
            members.append(it)
    return members


def _lineage_runners_for_suggest(
    primary: Mapping[str, Any] | None,
    top10: Sequence[Mapping[str, Any]],
    *,
    config: Any,
) -> list[Mapping[str, Any]]:
    """Lineage chip runners after primary (floors applied).

    1. If primary has a parent/descendant cluster in top-10 → that lineage.
    2. Else if a parent+descendant cluster exists in the other top-10 rows → that.
    3. Else empty (caller falls back to score-ordered floor-passers).
    """
    pcode = _item_code(primary) if primary is not None else ""
    if primary is not None:
        around = _lineage_members_around_primary(primary, top10)
        runners = _floor_sorted_lineage_members(
            around, config=config, exclude_codes={pcode} if pcode else set(),
        )
        if runners:
            return runners

    # Primary unrelated (or no primary lineage after floors): scan remaining top-10.
    others = [
        it for it in top10
        if _item_code(it) and _item_code(it) != pcode
    ]
    cluster = _lineage_cluster_in_items(others)
    return _floor_sorted_lineage_members(
        cluster, config=config, exclude_codes={pcode} if pcode else set(),
    )


def filter_scored_for_suggest(
    scored_pool: Sequence[Any] | None,
    chosen: Mapping[str, Any] | None = None,
    *,
    primary: Mapping[str, Any] | None = None,
    existing_alts: Sequence[Any] | None = None,
    recipe: Any = None,
) -> list[dict]:
    """Build NIC Suggest picks from the scored pool.

    Primary is always first (even below floor). Remaining chips: lineage from
    top-10 first (primary's cluster, else any parent+descendant cluster in the
    other top-10 rows), then fill leftover slots to the cap with score-ordered
    floor-passers. Cap defaults to 5.

    Match callers pass the captured recipe. Direct display tests may omit it
    and read the active standard once for that call.
    """
    if recipe is not None:
        if not getattr(recipe, "suggest_chip_floors", False):
            return []
        config = getattr(recipe, "suggest_config", None)
        if config is None:
            return []
    else:
        from app.services.classification.nic_scoring import nic_matching_active
        from app.services.classification.nco_matching import get_active_config

        if not nic_matching_active():
            return []

        try:
            config = get_active_config()
        except Exception:
            return []

    pool = [it for it in (scored_pool or []) if isinstance(it, Mapping)]
    # Prefer highest score per code when duplicates appear.
    best_by_code: dict[str, Mapping[str, Any]] = {}
    for item in pool:
        code = _item_code(item)
        if not code:
            continue
        prev = best_by_code.get(code)
        if prev is None or _item_score(item) > _item_score(prev):
            best_by_code[code] = item

    primary_src = primary if isinstance(primary, Mapping) else chosen
    picks: list[dict] = []
    seen: set[str] = set()

    primary_item: Mapping[str, Any] | None = None
    if isinstance(primary_src, Mapping):
        pcode = _item_code(primary_src)
        if pcode:
            # Prefer full scored-pool row for the primary when present.
            src = best_by_code.get(pcode, primary_src)
            primary_item = src
            pick = _shape_pick(src)
            # Preserve primary level/title from result when pool row is thin.
            if not pick.get("title"):
                pick["title"] = _item_title(primary_src)
            if primary_src.get("level") and not pick.get("level"):
                pick["level"] = primary_src.get("level")
            if primary_src.get("score") is not None and src is primary_src:
                try:
                    pick["score"] = round(float(primary_src.get("score")), 3)
                except (TypeError, ValueError):
                    pass
            picks.append(pick)
            seen.add(pcode)

    # existing_alts ignored as universe — full pool is the source (plan).
    _ = existing_alts

    ranked_pool = sorted(best_by_code.values(), key=_item_score, reverse=True)
    top10 = ranked_pool[:_LINEAGE_TOP_N]

    lineage_runners = _lineage_runners_for_suggest(
        primary_item, top10, config=config,
    )

    score_runners: list[Mapping[str, Any]] = []
    for code, item in best_by_code.items():
        if code in seen:
            continue
        if _passes_runner_up_floor(item, config=config):
            score_runners.append(item)
    score_runners.sort(key=_item_score, reverse=True)

    # Lineage first, then score fillers for any leftover slots under the cap.
    runners = list(lineage_runners) + [
        it for it in score_runners
        if _item_code(it) not in {_item_code(x) for x in lineage_runners}
    ]

    cap = suggest_max_candidates()
    for item in runners:
        if len(picks) >= cap:
            break
        pick = _shape_pick(item)
        code = str(pick.get("code") or "")
        if not code or code in seen:
            continue
        seen.add(code)
        picks.append(pick)

    return picks
