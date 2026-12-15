"""Pre-seed / import validation for classification standards.

Structural failures block activation. Source-count discrepancies are warnings
only — never fabricate codes to reconcile published counts. Reports are meant
to be persisted on the standard row.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Set, Tuple

from app.services.classification.hierarchy_engine import (
    HierarchyNode,
    HierarchyRegistry,
    build_registry,
    optional_prefix_ok,
)
from app.services.classification.standard_config import StandardHierarchyConfig


@dataclass
class ValidationReport:
    source_leaf_count: int = 0
    unique_leaf_codes: int = 0
    duplicate_leaf_codes: List[str] = field(default_factory=list)
    missing_parent_nodes: List[str] = field(default_factory=list)
    missing_titles: List[str] = field(default_factory=list)
    invalid_code_formats: List[str] = field(default_factory=list)
    unreachable_nodes: List[str] = field(default_factory=list)
    duplicate_nodes: List[str] = field(default_factory=list)
    leaf_node_mismatches: List[str] = field(default_factory=list)
    source_count_discrepancy: Optional[Dict[str, Any]] = None
    structural_errors: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)

    @property
    def structural_ok(self) -> bool:
        return not (
            self.duplicate_leaf_codes
            or self.missing_parent_nodes
            or self.missing_titles
            or self.invalid_code_formats
            or self.unreachable_nodes
            or self.duplicate_nodes
            or self.leaf_node_mismatches
            or self.structural_errors
        )

    @property
    def activation_blocked(self) -> bool:
        return not self.structural_ok

    def to_dict(self) -> dict:
        d = asdict(self)
        d["structural_ok"] = self.structural_ok
        d["activation_blocked"] = self.activation_blocked
        return d


def _roots(registry: HierarchyRegistry) -> List[HierarchyNode]:
    return [n for n in registry.nodes.values() if not n.parent_code]


def _reachable(registry: HierarchyRegistry) -> Set[Tuple[str, str]]:
    seen: Set[Tuple[str, str]] = set()
    stack = list(_roots(registry))
    while stack:
        node = stack.pop()
        key = (node.level, node.code)
        if key in seen:
            continue
        seen.add(key)
        for child in registry.nodes.values():
            if child.parent_level == node.level and child.parent_code == node.code:
                stack.append(child)
    return seen


def validate_import(
    *,
    config: StandardHierarchyConfig,
    leaf_rows: Sequence[dict],
    nodes: Sequence[HierarchyNode | dict],
    standard_id: str | None = None,
) -> ValidationReport:
    """Validate leaves + hierarchy nodes before activation."""
    from app.services.classification.code_text import raw_code_text, raw_title_text

    report = ValidationReport()
    sid = standard_id or config.id
    leaf_level = config.leaf_level
    levels = list(config.levels)
    level_index = {lv: i for i, lv in enumerate(levels)}
    root_level = levels[0] if levels else None

    # --- Leaves ---
    report.source_leaf_count = len(leaf_rows)
    codes: List[str] = []
    leaf_by_code: Dict[str, dict] = {}
    for row in leaf_rows:
        code = raw_code_text(row.get("code") or row.get("nco_code"))
        title = raw_title_text(row.get("title") or row.get("occupation_title"))
        if not code:
            report.missing_titles.append("(empty code)")
            continue
        if not title:
            report.missing_titles.append(code)
        codes.append(code)
        if code in leaf_by_code:
            report.duplicate_leaf_codes.append(code)
        leaf_by_code[code] = row
        if not config.validate_code(leaf_level, code):
            report.invalid_code_formats.append(f"{leaf_level}:{code}")

    report.unique_leaf_codes = len(set(codes))
    report.duplicate_leaf_codes = sorted(set(report.duplicate_leaf_codes))

    # --- Nodes (detect duplicate keys, conflicting titles / parents) ---
    first_by_key: Dict[Tuple[str, str], HierarchyNode] = {}
    node_objs: List[HierarchyNode] = []
    for raw in nodes:
        if isinstance(raw, HierarchyNode):
            node = raw
        else:
            code = raw_code_text(raw.get("code")) or str(raw.get("code") or "").strip()
            title = raw_title_text(raw.get("title")) or ""
            parent_code_raw = raw.get("parent_code")
            parent_level_raw = raw.get("parent_level")
            node = HierarchyNode(
                standard_id=str(raw.get("standard_id") or raw.get("standard") or sid),
                code=code,
                level=str(raw["level"]),
                title=title,
                parent_code=raw_code_text(parent_code_raw),
                parent_level=(
                    str(parent_level_raw).strip()
                    if parent_level_raw not in (None, "")
                    else None
                ),
            )
        key = (node.level, node.code)
        prior = first_by_key.get(key)
        if prior is not None:
            report.duplicate_nodes.append(f"{node.level}:{node.code}")
            if (prior.title or "") != (node.title or ""):
                report.structural_errors.append(
                    f"Conflicting titles for {node.level}:{node.code}: "
                    f"{prior.title!r} vs {node.title!r}"
                )
            if (prior.parent_level, prior.parent_code) != (
                node.parent_level,
                node.parent_code,
            ):
                report.structural_errors.append(
                    f"Conflicting parents for {node.level}:{node.code}: "
                    f"({prior.parent_level}:{prior.parent_code}) vs "
                    f"({node.parent_level}:{node.parent_code})"
                )
            continue
        first_by_key[key] = node
        if not node.title:
            report.missing_titles.append(f"{node.level}:{node.code}")
        if not config.validate_code(node.level, node.code):
            report.invalid_code_formats.append(f"{node.level}:{node.code}")
        node_objs.append(node)

    registry = build_registry(node_objs, config, standard_id=sid)
    # Parent existence / preceding-level / cycles are structural. Prefix
    # mismatches are warnings only — parent_code remains authoritative.
    for node in registry.nodes.values():
        is_root = root_level is not None and node.level == root_level
        if is_root:
            if node.parent_code or node.parent_level:
                report.structural_errors.append(
                    f"Root {node.level}:{node.code} must not have a parent"
                )
        elif not node.parent_code and not node.parent_level:
            report.missing_parent_nodes.append(
                f"Orphan {node.level}:{node.code} (no parent)"
            )
        else:
            if not node.parent_code or not node.parent_level:
                report.missing_parent_nodes.append(
                    f"Incomplete parent on {node.level}:{node.code}"
                )
            else:
                idx = level_index.get(node.level)
                expected_parent_level = (
                    levels[idx - 1] if idx is not None and idx > 0 else None
                )
                if (
                    expected_parent_level is not None
                    and node.parent_level != expected_parent_level
                ):
                    report.structural_errors.append(
                        f"Parent level for {node.level}:{node.code} must be "
                        f"{expected_parent_level}, got {node.parent_level}"
                    )
                parent = registry.resolve_parent(node)
                if parent is None:
                    report.missing_parent_nodes.append(
                        f"Missing parent ({node.parent_level}:{node.parent_code}) "
                        f"for {node.level}:{node.code}"
                    )
                elif not optional_prefix_ok(
                    parent.level, parent.code, node.level, node.code, config
                ):
                    report.warnings.append(
                        f"Prefix mismatch {parent.level}:{parent.code} → "
                        f"{node.level}:{node.code} (parent_code still authoritative)"
                    )
        # Cycle detection
        seen_cycle: Set[Tuple[str, str]] = set()
        current = node
        while current.parent_code and current.parent_level:
            key = (current.level, current.code)
            if key in seen_cycle:
                report.structural_errors.append(
                    f"Cycle involving {node.level}:{node.code}"
                )
                break
            seen_cycle.add(key)
            parent = registry.resolve_parent(current)
            if parent is None:
                break
            current = parent

    # Every leaf must resolve upward through the full preceding-level chain.
    if levels:
        for code in leaf_by_code:
            node = registry.get(leaf_level, code)
            if node is None:
                continue
            current = node
            for expected_level in reversed(levels):
                if current is None or current.level != expected_level:
                    report.structural_errors.append(
                        f"Leaf {code} does not resolve upward through {expected_level}"
                    )
                    break
                if current.level == root_level:
                    break
                current = registry.resolve_parent(current)

    reachable = _reachable(registry)
    for key, node in registry.nodes.items():
        if key not in reachable:
            report.unreachable_nodes.append(f"{node.level}:{node.code}")

    # --- Leaf ↔ node sync ---
    for code, row in leaf_by_code.items():
        node = registry.get(leaf_level, code)
        title = raw_title_text(row.get("title") or row.get("occupation_title")) or ""
        if node is None:
            report.leaf_node_mismatches.append(f"leaf {code} has no {leaf_level} node")
        elif node.title != title:
            report.leaf_node_mismatches.append(
                f"title mismatch leaf/node for {code}: {title!r} vs {node.title!r}"
            )
    for key, node in registry.nodes.items():
        if node.level == leaf_level and node.code not in leaf_by_code:
            report.leaf_node_mismatches.append(
                f"{leaf_level} node {node.code} has no leaf concordance row"
            )

    # --- Source count discrepancy (warning only) ---
    if config.expected_leaf_count is not None:
        extracted = report.unique_leaf_codes
        expected = config.expected_leaf_count
        if extracted != expected:
            report.source_count_discrepancy = {
                "expected": expected,
                "extracted": extracted,
                "delta": extracted - expected,
            }
            report.warnings.append(
                f"Source leaf count {extracted} differs from published/expected "
                f"{expected}; not fabricating codes to reconcile."
            )

    report.duplicate_nodes = sorted(set(report.duplicate_nodes))
    report.invalid_code_formats = sorted(set(report.invalid_code_formats))
    report.missing_titles = sorted(set(report.missing_titles))
    report.unreachable_nodes = sorted(set(report.unreachable_nodes))
    report.leaf_node_mismatches = sorted(set(report.leaf_node_mismatches))
    report.structural_errors = sorted(set(report.structural_errors))
    report.missing_parent_nodes = sorted(set(report.missing_parent_nodes))
    return report
