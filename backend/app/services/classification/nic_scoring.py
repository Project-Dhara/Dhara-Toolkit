"""NIC Sub-class scoring + same-title lineage collapse (NIC matching only).

Does not mutate leaf titles, tokens, or search_text. Retrieval indexes are unchanged.
Lineage helpers never invent deeper codes; they only filter/re-rank candidates already present.
"""

from __future__ import annotations

import logging
import re
from typing import Any, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

# Keys ``_combine`` reads from a weight table (context/hierarchy gated by flags).
_COMBINE_REQUIRED_KEYS = frozenset({
    "semantic",
    "rerank",
    "lexical",
    "context",
    "hierarchy",
})

# Pipeline storage levels → canonical NIC levels.
_PIPELINE_TO_CANONICAL = {
    "occupation": "subclass",
    "family": "class",
    "group": "group",
    "subdivision": "division",  # NIC Division (2-digit)
    "division": "section",  # storage slot for Section when letter; see nic_is_section_node
    "section": "section",
    "class": "class",
    "subclass": "subclass",
}

# Canonical NIC depth (shallow → deep).
_CANONICAL_DEPTH = {
    "section": 0,
    "division": 1,
    "group": 2,
    "class": 3,
    "subclass": 4,
}

_ROW_ANCESTOR_SLOTS = (
    "family_code",
    "group_code",
    "subdivision_code",
    "division_code",
)


def nic_matching_active() -> bool:
    """True when the active matcher config is NIC 2008 or NIC 2025."""
    try:
        from app.services.classification.nco_matching import get_active_config

        sid = str(getattr(get_active_config(), "id", "") or "").strip().lower()
    except Exception:
        return False
    return sid.startswith("nic_")


def resolve_nic_standard_id(standard_id: Any = None) -> Optional[str]:
    """Return a known NIC standard id, or None (never defaults to nic_2025)."""
    sid = str(standard_id or "").strip().lower()
    if not sid:
        try:
            from app.services.classification.nco_matching import get_active_config

            sid = str(getattr(get_active_config(), "id", "") or "").strip().lower()
        except Exception:
            return None
    if not sid.startswith("nic_"):
        return None
    try:
        from app.services.classification.standard_config import get_config

        cfg = get_config(sid)
    except Exception:
        return None
    if cfg is None:
        return None
    return str(cfg.id)


def _class_weights_valid(raw: Any) -> bool:
    if not isinstance(raw, Mapping):
        return False
    return _COMBINE_REQUIRED_KEYS.issubset(raw.keys())


def nic_leaf_combine_weights() -> Optional[dict]:
    """NIC Class-level weight dict for Sub-class ``_combine``, or ``None``.

    Returns a copy of ``get_active_config().weights["class"]`` when NIC is
    active and the table has the keys ``_combine`` expects. Missing/invalid
    config logs an error and returns ``None`` so callers skip the override
    (existing occupation ``_combine`` recipe). Never substitutes occupation
    weights as a silent Class fallback.
    """
    if not nic_matching_active():
        return None
    try:
        from app.services.classification.nco_matching import get_active_config

        raw = (getattr(get_active_config(), "weights", None) or {}).get("class")
    except Exception:
        logger.error(
            "NIC Sub-class scoring: failed to read active config class weights",
            exc_info=True,
        )
        return None
    if not _class_weights_valid(raw):
        logger.error(
            "NIC Sub-class scoring: missing or invalid weights['class'] "
            "(need keys %s); skipping Class-level override",
            sorted(_COMBINE_REQUIRED_KEYS),
        )
        return None
    return dict(raw)


def nic_leaf_scoring_config() -> dict:
    """Read-only NIC leaf scoring policy (titles/tokens/search_text are not rewritten)."""
    return {
        "nic_active": nic_matching_active(),
        "combine_weights": nic_leaf_combine_weights(),
        "preserve_subclass_title": True,
        "preserve_subclass_tokens": True,
        "preserve_subclass_search_text": True,
    }


def _item_code(item: Any) -> str:
    if not isinstance(item, Mapping):
        return ""
    code = item.get("code") or item.get("nco_code")
    if not code and isinstance(item.get("doc"), Mapping):
        doc = item["doc"]
        code = doc.get("code") or doc.get("nco_code")
    return str(code or "").strip()


def _item_level(item: Any) -> str:
    if not isinstance(item, Mapping):
        return ""
    level = item.get("level")
    if not level and isinstance(item.get("doc"), Mapping):
        level = item["doc"].get("level")
    return str(level or "").strip().lower()


def _item_doc(item: Any) -> Optional[Mapping]:
    if not isinstance(item, Mapping):
        return None
    doc = item.get("doc")
    if isinstance(doc, Mapping):
        return doc
    # Flat doc-like dict (exact hierarchy nodes).
    if "norm_title" in item or "row" in item:
        return item
    return None


def _item_row(item: Any) -> Optional[Mapping]:
    doc = _item_doc(item)
    if doc is None:
        return None
    row = doc.get("row")
    return row if isinstance(row, Mapping) else None


def nic_title_key(item: Any) -> str:
    """Normalized title key for same-title grouping."""
    if isinstance(item, str):
        return _normalize_title_key(item)
    if not isinstance(item, Mapping):
        return ""
    doc = _item_doc(item)
    if doc is not None:
        nt = doc.get("norm_title")
        if nt:
            return str(nt).strip().lower()
        title = doc.get("title")
        if title:
            return _normalize_title_key(str(title))
    title = item.get("title") or item.get("occupation_title")
    return _normalize_title_key(str(title or ""))


def _normalize_title_key(title: str) -> str:
    t = (title or "").lower().strip()
    t = re.sub(r"[^a-z0-9\s]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


def _canonical_level(level: str, code: str = "") -> Optional[str]:
    """Map pipeline/canonical level (+ code) to a NIC canonical level."""
    lvl = str(level or "").strip().lower()
    code_s = str(code or "").strip()
    if not lvl:
        return None
    if lvl == "division":
        # Storage slot: letter → section; digit → could be mislabeled; prefer letter check.
        if code_s and code_s.isalpha() and len(code_s) == 1:
            return "section"
        if code_s.isdigit():
            return "division"
        return "section"
    return _PIPELINE_TO_CANONICAL.get(lvl, lvl if lvl in _CANONICAL_DEPTH else None)


def nic_level_depth(level: Any, code: Any = "") -> int:
    """Depth for ranking (higher = deeper). Unknown → -1."""
    canon = _canonical_level(str(level or ""), str(code or ""))
    if canon is None:
        return -1
    return _CANONICAL_DEPTH.get(canon, -1)


def nic_is_section_node(item: Any) -> bool:
    """True for NIC Section (letter code / canonical section)."""
    if not isinstance(item, Mapping):
        return False
    code = _item_code(item)
    level = _item_level(item)
    if level in ("section",):
        return True
    if code and code.isalpha() and len(code) == 1:
        return True
    # Pipeline hierarchy stores Section as level=division with letter code.
    if level == "division" and code and code.isalpha() and len(code) == 1:
        return True
    return False


def nic_is_hierarchy_ancestor(ancestor: Any, descendant: Any) -> bool:
    """True when ``ancestor`` is a NIC hierarchy parent of ``descendant``.

    Uses row ancestor slots and/or digit-code prefix + shallower depth.
    Unlike ``nic_is_ancestor_of``, does **not** require matching titles
    (Suggest lineage needs class/subclass pairs with different titles).
    """
    if not isinstance(ancestor, Mapping) or not isinstance(descendant, Mapping):
        return False
    a_code = _item_code(ancestor)
    b_code = _item_code(descendant)
    a_level = _item_level(ancestor)
    b_level = _item_level(descendant)
    if not a_code or not b_code or a_code == b_code:
        return False
    if nic_is_section_node(ancestor) or nic_is_section_node(descendant):
        return False
    a_depth = nic_level_depth(a_level, a_code)
    b_depth = nic_level_depth(b_level, b_code)
    if a_depth < 0 or b_depth < 0 or a_depth >= b_depth:
        return False

    row = _item_row(descendant)
    if row is not None and _row_lists_ancestor(row, a_code):
        return True

    # Digit prefix nest (any depth), e.g. class 0112 → subclass 011201.
    if a_code.isdigit() and b_code.isdigit() and b_code.startswith(a_code):
        return len(b_code) > len(a_code)
    return False


def _row_lists_ancestor(row: Mapping, ancestor_code: str) -> bool:
    ac = str(ancestor_code or "").strip()
    if not ac:
        return False
    for slot in _ROW_ANCESTOR_SLOTS:
        if str(row.get(slot) or "").strip() == ac:
            return True
    return False


def _zero_suffix_adjacent(
    parent_code: str,
    child_code: str,
    parent_canon: str,
    child_canon: str,
    *,
    standard_id: str,
) -> bool:
    """True when child is zeros-only extension of parent on a valid adjacent NIC edge."""
    if not parent_code.isdigit() or not child_code.isdigit():
        return False
    if not child_code.startswith(parent_code):
        return False
    suffix = child_code[len(parent_code):]
    if not suffix or set(suffix) != {"0"}:
        return False
    try:
        from app.services.classification.standard_config import get_config

        cfg = get_config(standard_id)
    except Exception:
        return False
    if cfg is None:
        return False
    if (parent_canon, child_canon) not in cfg.prefix_edges:
        return False
    if not cfg.validate_code(parent_canon, parent_code):
        return False
    if not cfg.validate_code(child_canon, child_code):
        return False
    return True


def nic_is_ancestor_of(
    ancestor: Any,
    descendant: Any,
    *,
    standard_id: Any = None,
) -> bool:
    """Directed same-title ancestry. False on siblings / missing evidence / Section."""
    if not isinstance(ancestor, Mapping) or not isinstance(descendant, Mapping):
        return False
    a_code = _item_code(ancestor)
    b_code = _item_code(descendant)
    a_level = _item_level(ancestor)
    b_level = _item_level(descendant)
    if not a_code or not b_code or not a_level or not b_level:
        return False
    if a_code == b_code:
        return False
    if nic_title_key(ancestor) != nic_title_key(descendant):
        return False
    if nic_is_section_node(ancestor) or nic_is_section_node(descendant):
        # Section never participates in zero-suffix; row may still link digit child → letter.
        # Prefer row evidence only for Section→digit (ancestor is section).
        if nic_is_section_node(ancestor) and not nic_is_section_node(descendant):
            row = _item_row(descendant)
            if row is not None and _row_lists_ancestor(row, a_code):
                return True
        return False

    # Prefer explicit ancestor columns on the descendant.
    row = _item_row(descendant)
    if row is not None and _row_lists_ancestor(row, a_code):
        a_depth = nic_level_depth(a_level, a_code)
        b_depth = nic_level_depth(b_level, b_code)
        if a_depth >= 0 and b_depth >= 0:
            return a_depth < b_depth
        return True

    sid = resolve_nic_standard_id(standard_id)
    if sid is None:
        return False
    a_canon = _canonical_level(a_level, a_code)
    b_canon = _canonical_level(b_level, b_code)
    if not a_canon or not b_canon:
        return False
    return _zero_suffix_adjacent(
        a_code, b_code, a_canon, b_canon, standard_id=sid,
    )


def collapse_same_title_lineage(
    items: Sequence[Any],
    *,
    standard_id: Any = None,
) -> list:
    """Drop dominated same-title ancestors; keep incomparable survivors.

    Pairwise only. Does not mutate ``items``. Idempotent. Requires explicit
    ``standard_id`` for zero-suffix fallback (no nic_2025 default).
    """
    seq = list(items or [])
    if len(seq) <= 1:
        return list(seq)

    sid = resolve_nic_standard_id(standard_id)
    # Unknown standard: still allow row-column ancestry; zero-suffix will fail closed.
    dominated: set[int] = set()
    n = len(seq)
    for i in range(n):
        for j in range(n):
            if i == j or i in dominated:
                continue
            if nic_is_ancestor_of(seq[i], seq[j], standard_id=sid):
                dominated.add(i)
    return [seq[i] for i in range(n) if i not in dominated]


def filter_nic_match_candidates(
    items: Sequence[Any],
    *,
    standard_id: Any = None,
    recipe: Any = None,
) -> list:
    """Drop NIC Section nodes then collapse same-title lineages (NIC only).

    No-op when NIC matching is not active. Does not mutate ``items``.
    A captured recipe decides the NIC branch and standard id for a match.
    """
    seq = list(items or [])
    if recipe is not None:
        if not getattr(recipe, "nic_filters", False):
            return seq
        sid = resolve_nic_standard_id(getattr(recipe, "config_key", None) or standard_id)
    else:
        if not nic_matching_active():
            return seq
        sid = resolve_nic_standard_id(standard_id)
    without_section = [it for it in seq if not nic_is_section_node(it)]
    return collapse_same_title_lineage(without_section, standard_id=sid)
