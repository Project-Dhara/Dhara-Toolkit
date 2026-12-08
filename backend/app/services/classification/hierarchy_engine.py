"""Generic hierarchy engine: parent-linked nodes, validation, ancestors, scoring.

Parent resolution is always ``(standard_id, parent_level, parent_code)``.
Prefix checks are optional and only on configured numeric nest edges.
Result payloads are standard-neutral (no NCO-named fields).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from app.services.classification.standard_config import (
    LevelKey,
    StandardHierarchyConfig,
)


@dataclass
class HierarchyNode:
    standard_id: str
    code: str
    level: LevelKey
    title: str
    parent_code: Optional[str] = None
    parent_level: Optional[LevelKey] = None

    @property
    def key(self) -> Tuple[str, str, str]:
        return (self.standard_id, self.level, self.code)

    def parent_key(self) -> Optional[Tuple[str, str, str]]:
        if not self.parent_code or not self.parent_level:
            return None
        return (self.standard_id, self.parent_level, self.parent_code)


@dataclass
class HierarchyRegistry:
    """In-memory node store scoped by standard_id."""

    standard_id: str
    config: StandardHierarchyConfig
    nodes: Dict[Tuple[str, str], HierarchyNode] = field(default_factory=dict)
    # (level, code) → node for this standard only

    def get(self, level: LevelKey, code: str) -> Optional[HierarchyNode]:
        return self.nodes.get((level, str(code)))

    def add(self, node: HierarchyNode) -> None:
        if node.standard_id != self.standard_id:
            raise ValueError(
                f"Node standard {node.standard_id!r} != registry {self.standard_id!r}"
            )
        self.nodes[(node.level, node.code)] = node

    def resolve_parent(self, node: HierarchyNode) -> Optional[HierarchyNode]:
        pk = node.parent_key()
        if pk is None:
            return None
        _sid, parent_level, parent_code = pk
        # Enforce standard scope — never look up bare code across standards.
        return self.get(parent_level, parent_code)

    def ancestors(self, code: str, level: LevelKey) -> List[Dict[str, str]]:
        """Root → parent of node (shallow first). Built only via parent walks."""
        node = self.get(level, code)
        if node is None:
            return []
        parents: List[HierarchyNode] = []
        seen: Set[Tuple[str, str]] = {(node.level, node.code)}
        current = node
        while True:
            parent = self.resolve_parent(current)
            if parent is None:
                break
            pk = (parent.level, parent.code)
            if pk in seen:
                break  # cycle
            seen.add(pk)
            parents.append(parent)
            current = parent
        parents.reverse()
        return [
            {"level": n.level, "code": n.code, "title": n.title}
            for n in parents
        ]

    def ancestor_nodes(self, code: str, level: LevelKey) -> List[HierarchyNode]:
        out: List[HierarchyNode] = []
        for item in self.ancestors(code, level):
            n = self.get(item["level"], item["code"])
            if n:
                out.append(n)
        return out


def build_registry(
    nodes: Iterable[HierarchyNode | dict],
    config: StandardHierarchyConfig,
    *,
    standard_id: str | None = None,
) -> HierarchyRegistry:
    sid = standard_id or config.id
    reg = HierarchyRegistry(standard_id=sid, config=config)
    for raw in nodes:
        if isinstance(raw, HierarchyNode):
            node = raw
        else:
            node = HierarchyNode(
                standard_id=str(raw.get("standard_id") or raw.get("standard") or sid),
                code=str(raw["code"]),
                level=str(raw["level"]),
                title=str(raw.get("title") or ""),
                parent_code=(
                    str(raw["parent_code"])
                    if raw.get("parent_code") not in (None, "")
                    else None
                ),
                parent_level=(
                    str(raw["parent_level"])
                    if raw.get("parent_level") not in (None, "")
                    else None
                ),
            )
        reg.add(node)
    return reg


def _both_digit_codes(a: str, b: str) -> bool:
    return bool(a) and bool(b) and a.isdigit() and b.isdigit()


def optional_prefix_ok(
    parent_level: LevelKey,
    parent_code: str,
    child_level: LevelKey,
    child_code: str,
    config: StandardHierarchyConfig,
) -> bool:
    """True when prefix check is N/A or passes. False = broken numeric nest edge."""
    edge = (parent_level, child_level)
    if edge not in config.prefix_edges:
        return True
    if not _both_digit_codes(parent_code, child_code):
        return True
    return child_code.startswith(parent_code)


def validate_node_links(
    registry: HierarchyRegistry,
) -> List[str]:
    """Return structural error messages (empty = ok)."""
    errors: List[str] = []
    config = registry.config
    for node in registry.nodes.values():
        if node.parent_code or node.parent_level:
            if not node.parent_code or not node.parent_level:
                errors.append(
                    f"Incomplete parent on {node.level}:{node.code}"
                )
                continue
            parent = registry.resolve_parent(node)
            if parent is None:
                errors.append(
                    f"Missing parent ({node.parent_level}:{node.parent_code}) "
                    f"for {node.level}:{node.code}"
                )
                continue
            if not optional_prefix_ok(
                parent.level, parent.code, node.level, node.code, config
            ):
                errors.append(
                    f"Prefix mismatch {parent.level}:{parent.code} → "
                    f"{node.level}:{node.code}"
                )
        # Cycle check via ancestors walk
        seen: Set[Tuple[str, str]] = set()
        current = node
        while current.parent_code and current.parent_level:
            key = (current.level, current.code)
            if key in seen:
                errors.append(f"Cycle involving {node.level}:{node.code}")
                break
            seen.add(key)
            parent = registry.resolve_parent(current)
            if parent is None:
                break
            current = parent
    return errors


def result_payload(
    *,
    standard_id: str,
    code: str,
    level: LevelKey,
    title: str,
    ancestors: Sequence[Dict[str, str]],
    **envelope: Any,
) -> Dict[str, Any]:
    """Standard-neutral match body. No division_code / occupation_code fields."""
    body = {
        "standard_id": standard_id,
        "code": str(code),
        "level": level,
        "title": title,
        "ancestors": list(ancestors),
    }
    for k, v in envelope.items():
        if k in (
            "division_code", "division_title",
            "subdivision_code", "subdivision_title",
            "group_code", "group_title",
            "family_code", "family_title",
            "occupation_code", "occupation_title",
            "nco_code",
        ):
            continue
        body[k] = v
    return body


def build_result_from_registry(
    registry: HierarchyRegistry,
    code: str,
    level: LevelKey,
    **envelope: Any,
) -> Optional[Dict[str, Any]]:
    node = registry.get(level, code)
    if node is None:
        return None
    ancs = registry.ancestors(code, level)
    return result_payload(
        standard_id=registry.standard_id,
        code=node.code,
        level=node.level,
        title=node.title,
        ancestors=ancs,
        **envelope,
    )


def validate_and_rebuild(
    result: dict | None,
    registry: HierarchyRegistry | None,
    *,
    demote_on_prefix_failure: bool = True,
) -> dict | None:
    """Validate coded result against registry; fill ancestors via parent walk.

    Prefix checks only on config.prefix_edges for digit-digit pairs.
    Does not attach NCO-named fields — use ``nco_shim_from_payload`` at HTTP boundary.
    """
    if not result or not isinstance(result, dict):
        return result
    if result.get("status") == "not_an_occupation":
        return result
    code = str(result.get("code") or "").strip()
    if not code:
        return result
    level = (result.get("level") or registry.config.leaf_level if registry else "occupation")
    level = str(level).lower()
    # Legacy NCO rewrite kept at adapter boundary, not here.

    if registry is None:
        return result

    node = registry.get(level, code)
    if node is None:
        out = dict(result)
        out["status"] = "needs_review"
        out["auto_fill"] = False
        out["needs_manual_review"] = True
        out["confidence"] = "low"
        out["reason"] = (
            (out.get("reason") or "")
            + " Hierarchy validation failed: code not found in the active registry."
        ).strip()
        return out

    ancs = registry.ancestors(code, level)
    out = result_payload(
        standard_id=registry.standard_id,
        code=node.code,
        level=node.level,
        title=node.title,
        ancestors=ancs,
        **{
            k: v
            for k, v in result.items()
            if k
            not in {
                "standard_id", "code", "level", "title", "ancestors",
                "division_code", "division_title",
                "subdivision_code", "subdivision_title",
                "group_code", "group_title",
                "family_code", "family_title",
                "occupation_code", "occupation_title", "nco_code",
            }
        },
    )
    # Preserve score/status fields from result already copied via envelope filter above.
    for k in (
        "status", "score", "confidence", "auto_fill", "needs_manual_review",
        "reason", "source", "alternatives", "candidates", "ambiguous", "signals",
    ):
        if k in result and k not in out:
            out[k] = result[k]

    # Walk parents: missing parent is always structural. Optional digit prefix
    # demotion is for standards where nest codes are reliable (e.g. NCO); NIC
    # keeps parent_code authoritative even when official codes are non-prefix.
    use_prefix_demote = demote_on_prefix_failure and registry.config.id.startswith("nco_")
    current = node
    while current.parent_code and current.parent_level:
        parent = registry.resolve_parent(current)
        if parent is None:
            out["status"] = "needs_review"
            out["auto_fill"] = False
            out["needs_manual_review"] = True
            out["confidence"] = "medium"
            out["reason"] = (
                (out.get("reason") or "")
                + " Hierarchy validation failed: parent codes are inconsistent."
            ).strip()
            break
        if use_prefix_demote and not optional_prefix_ok(
            parent.level, parent.code, current.level, current.code, registry.config
        ):
            out["status"] = "needs_review"
            out["auto_fill"] = False
            out["needs_manual_review"] = True
            out["confidence"] = "medium"
            out["reason"] = (
                (out.get("reason") or "")
                + " Hierarchy validation failed: parent codes are inconsistent."
            ).strip()
            break
        current = parent
    return out


def hierarchy_consistency_score(
    query_tokens: Set[str],
    own_tokens: Set[str],
    ancestor_token_sets: Sequence[Set[str]],
    *,
    is_leaf: bool,
) -> float:
    """Parent agreement from ancestor walks (not fixed NCO field names)."""
    if not query_tokens:
        return 0.0
    if not is_leaf:
        if not own_tokens or not (query_tokens & own_tokens):
            return 0.0
        own_cover = len(query_tokens & own_tokens) / len(query_tokens)
        parents: Set[str] = set()
        for ts in ancestor_token_sets:
            parents |= ts
        parents -= own_tokens
        parent_cover = (len(query_tokens & parents) / len(query_tokens)) if parents else 0.0
        return min(1.0, 0.85 * own_cover + 0.15 * parent_cover)

    path: Set[str] = set(own_tokens)
    for ts in ancestor_token_sets:
        path |= ts
    cover = len(query_tokens & path) / len(query_tokens)
    parent = 0.0
    for ts in ancestor_token_sets:
        if ts and query_tokens <= ts:
            parent = 1.0
            break
    return 0.5 * cover + 0.5 * parent


def nco_shim_from_payload(payload: dict) -> dict:
    """HTTP/legacy adapter: expand ancestors into NCO-named fields.

    Only for NCO-shaped configs. Engine results must not include these fields.
    """
    if not payload or not isinstance(payload, dict):
        return payload
    out = dict(payload)
    level = (out.get("level") or "").lower()
    code = str(out.get("code") or "")
    title = out.get("title")
    by_level = {a["level"]: a for a in (out.get("ancestors") or []) if a.get("level")}
    mapping = {
        "division": ("division_code", "division_title"),
        "subdivision": ("subdivision_code", "subdivision_title"),
        "group": ("group_code", "group_title"),
        "family": ("family_code", "family_title"),
    }
    for lvl, (ck, tk) in mapping.items():
        node = by_level.get(lvl)
        if node:
            out[ck] = node.get("code")
            out[tk] = node.get("title")
        elif level == lvl:
            out[ck] = code
            out[tk] = title
        else:
            out.setdefault(ck, None)
            out.setdefault(tk, None)
    if level == "occupation":
        out["nco_code"] = code
        out["occupation_code"] = code
        out["occupation_title"] = title
    else:
        out.setdefault("nco_code", None)
        out.setdefault("occupation_code", None)
        out.setdefault("occupation_title", None)
    return out


def derive_nco_nodes_from_leaves(
    rows: Sequence[dict],
    *,
    standard_id: str = "nco_2015",
) -> List[HierarchyNode]:
    """Build parent-linked nodes from denormalized NCO leaf concordance rows."""
    nodes: Dict[Tuple[str, str], HierarchyNode] = {}

    def put(level, code, title, parent_level=None, parent_code=None):
        code = str(code or "").strip()
        title = str(title or "").strip()
        if not code or not title:
            return
        key = (level, code)
        if key not in nodes:
            nodes[key] = HierarchyNode(
                standard_id=standard_id,
                code=code,
                level=level,
                title=title,
                parent_code=str(parent_code).strip() if parent_code else None,
                parent_level=parent_level,
            )

    for row in rows:
        div_c = str(row.get("division_code") or "").strip()
        div_t = str(row.get("division_title") or "").strip()
        sub_c = str(row.get("subdivision_code") or "").strip()
        sub_t = str(row.get("subdivision_title") or "").strip()
        grp_c = str(row.get("group_code") or "").strip()
        grp_t = str(row.get("group_title") or "").strip()
        fam_c = str(row.get("family_code") or "").strip()
        fam_t = str(row.get("family_title") or "").strip()
        occ_c = str(row.get("nco_code") or row.get("code") or "").strip()
        occ_t = str(row.get("occupation_title") or row.get("title") or "").strip()

        put("division", div_c, div_t)
        put("subdivision", sub_c, sub_t, "division", div_c)
        put("group", grp_c, grp_t, "subdivision", sub_c)
        put("family", fam_c, fam_t, "group", grp_c)
        put("occupation", occ_c, occ_t, "family", fam_c)

    return list(nodes.values())


# Map NIC semantic levels ↔ legacy NCO storage column slots (transition).
NIC_TO_STORAGE_LEVEL = {
    "section": "division",
    "division": "subdivision",
    "group": "group",
    "class": "family",
    "subclass": "occupation",
}
STORAGE_TO_NIC_LEVEL = {v: k for k, v in NIC_TO_STORAGE_LEVEL.items()}


def storage_row_from_nic_leaf(
    *,
    section_code, section_title,
    division_code, division_title,
    group_code, group_title,
    class_code, class_title,
    subclass_code, subclass_title,
) -> dict:
    """Denormalized leaf row using NCO column names for the active working table."""
    return {
        "nco_code": str(subclass_code),
        "occupation_title": str(subclass_title),
        "division_code": str(section_code) if section_code else None,
        "division_title": str(section_title) if section_title else None,
        "subdivision_code": str(division_code) if division_code else None,
        "subdivision_title": str(division_title) if division_title else None,
        "group_code": str(group_code) if group_code else None,
        "group_title": str(group_title) if group_title else None,
        "family_code": str(class_code) if class_code else None,
        "family_title": str(class_title) if class_title else None,
        "qp_nos_reference": None,
    }
