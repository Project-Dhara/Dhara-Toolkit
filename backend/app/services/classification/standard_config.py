"""Per-standard hierarchy configuration for the generic classification engine.

NCO 2015, NIC 2008, and NIC 2025 each register independent configs. Code-format
rules are per standard and per level — never shared across years.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, FrozenSet, Optional, Sequence, Tuple


LevelKey = str
PrefixEdge = Tuple[LevelKey, LevelKey]


@dataclass(frozen=True)
class LevelCodeFormat:
    """Format predicates for one hierarchy level within one standard."""

    level: LevelKey
    # Digits-only width (zero-padded). None = not a fixed-width digit code.
    digit_width: Optional[int] = None
    # Single uppercase letter section (e.g. NIC A–V).
    letter_alphabet: Optional[str] = None
    # NCO occupation-style dotted codes (e.g. 1111.0100).
    allow_dotted: bool = False
    # Optional extra full-match pattern (anchored by caller).
    pattern: Optional[re.Pattern[str]] = None

    def matches(self, code: str) -> bool:
        s = str(code or "").strip()
        if not s:
            return False
        if self.pattern is not None:
            return bool(self.pattern.fullmatch(s))
        if self.letter_alphabet is not None:
            return len(s) == 1 and s.upper() in self.letter_alphabet and s.isalpha()
        if self.allow_dotted:
            if re.fullmatch(r"\d{1,4}(?:\.\d+)+", s):
                return True
            if self.digit_width is not None:
                return s.isdigit() and len(s) == self.digit_width
            return bool(re.fullmatch(r"\d{1,4}", s))
        if self.digit_width is not None:
            return s.isdigit() and len(s) == self.digit_width
        return False

    def normalize(self, raw) -> Optional[str]:
        """Return a string code, applying width padding when safe. Never invents codes."""
        from app.services.classification.code_text import raw_code_text

        s = raw_code_text(raw)
        if s is None:
            return None
        if self.letter_alphabet is not None:
            s = s.upper()
            return s if self.matches(s) else None
        if self.digit_width is not None and s.isdigit():
            if len(s) > self.digit_width:
                return None
            padded = s.zfill(self.digit_width)
            return padded if self.matches(padded) else None
        if self.allow_dotted:
            return s if self.matches(s) else None
        return s if self.matches(s) else None


@dataclass(frozen=True)
class ResidualProfile:
    """Structural + optional domain residual vocabulary for one standard."""

    id: str
    # Taxonomy-neutral markers (n.e.c., other…).
    use_structural: bool = True
    # Domain extras (occupation vs industry). Empty = structural only.
    domain_residual_labels: FrozenSet[str] = field(default_factory=frozenset)
    domain_residual_tokens: FrozenSet[str] = field(default_factory=frozenset)
    domain_aggregate_labels: FrozenSet[str] = field(default_factory=frozenset)
    # NCO-only: treat pure residual input as "not an occupation".
    not_classifiable_on_residual_input: bool = False
    domain_stop_tokens: FrozenSet[str] = field(default_factory=frozenset)


@dataclass(frozen=True)
class StandardHierarchyConfig:
    id: str
    display_name: str
    levels: Tuple[LevelKey, ...]  # shallow → deep
    leaf_level: LevelKey
    code_formats: Tuple[LevelCodeFormat, ...]
    prefix_edges: FrozenSet[PrefixEdge]
    header_code: str
    header_definition: str
    residual_profile_id: str
    # Level-keyed weights (same shape as today's _LEVEL_WEIGHTS for NCO).
    weights: dict
    level_auto: dict
    # Column name heuristic tags: "occupation" | "industry"
    column_heuristic: str = "occupation"
    # Optional expected published leaf count for discrepancy warnings.
    expected_leaf_count: Optional[int] = None
    # Bundled data filenames under backend/data/ (optional).
    concordance_filename: Optional[str] = None
    hierarchy_nodes_filename: Optional[str] = None
    # NIC Suggest chip floors (canonical level → min score). Empty for NCO.
    level_suggest: dict = field(default_factory=dict)

    def format_for(self, level: LevelKey) -> Optional[LevelCodeFormat]:
        for fmt in self.code_formats:
            if fmt.level == level:
                return fmt
        return None

    def looks_like_code(self, value) -> bool:
        """True when value matches any configured level format for this standard."""
        s = str(value or "").strip()
        if not s:
            return False
        return any(fmt.matches(s) for fmt in self.code_formats)

    def validate_code(self, level: LevelKey, code: str) -> bool:
        fmt = self.format_for(level)
        if fmt is None:
            return bool(str(code or "").strip())
        return fmt.matches(str(code or "").strip())

    def infer_level(self, code: str) -> Optional[LevelKey]:
        """Identify level from format tables. Ambiguous → None (do not guess)."""
        s = str(code or "").strip()
        if not s:
            return None
        hits = [fmt.level for fmt in self.code_formats if fmt.matches(s)]
        if len(hits) == 1:
            return hits[0]
        return None

    def normalize_code(self, level: LevelKey, raw) -> Optional[str]:
        fmt = self.format_for(level)
        if fmt is None:
            s = str(raw).strip() if raw is not None else ""
            return s or None
        return fmt.normalize(raw)

    def deep_to_shallow(self) -> Tuple[LevelKey, ...]:
        return tuple(reversed(self.levels))


# --- Residual profile ids (definitions live in residual_profiles.py) ---
RESIDUAL_NCO = "nco_occupation"
RESIDUAL_NIC_INDUSTRY = "nic_industry"

# --- NCO 2015 ---
_NCO_WEIGHTS = {
    "occupation": {
        "semantic": 0.30, "rerank": 0.30, "lexical": 0.15,
        "alias": 0.10, "context": 0.10, "hierarchy": 0.05,
    },
    "family": {
        "semantic": 0.15, "rerank": 0.35, "lexical": 0.35,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "group": {
        "semantic": 0.15, "rerank": 0.35, "lexical": 0.35,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "subdivision": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
    "division": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
}
_NCO_LEVEL_AUTO = {
    "occupation": 0.90,
    "family": 0.80,
    "group": 0.82,
    "subdivision": 0.84,
    "division": 0.86,
}

NCO_2015 = StandardHierarchyConfig(
    id="nco_2015",
    display_name="NCO 2015",
    levels=("division", "subdivision", "group", "family", "occupation"),
    leaf_level="occupation",
    code_formats=(
        LevelCodeFormat(level="division", digit_width=1, allow_dotted=False),
        # Division can also be 1–2 digits in practice (1..9).
        LevelCodeFormat(level="subdivision", digit_width=2),
        LevelCodeFormat(level="group", digit_width=3),
        LevelCodeFormat(level="family", digit_width=4),
        LevelCodeFormat(level="occupation", allow_dotted=True, digit_width=4),
    ),
    prefix_edges=frozenset({
        ("division", "subdivision"),
        ("subdivision", "group"),
        ("group", "family"),
        # occupation dotted codes are not pure digit prefixes of family.
    }),
    header_code="NCO 2015 codes",
    header_definition="NCO definition",
    residual_profile_id=RESIDUAL_NCO,
    weights=_NCO_WEIGHTS,
    level_auto=_NCO_LEVEL_AUTO,
    column_heuristic="occupation",
    concordance_filename="nco_2015_concordance.csv",
)

# NCO division codes are often 1 digit; widen division matcher.
# Rebuild with a custom format that accepts 1–2 digit divisions without forcing width.
NCO_2015 = StandardHierarchyConfig(
    id=NCO_2015.id,
    display_name=NCO_2015.display_name,
    levels=NCO_2015.levels,
    leaf_level=NCO_2015.leaf_level,
    code_formats=(
        LevelCodeFormat(level="division", pattern=re.compile(r"\d{1,2}")),
        LevelCodeFormat(level="subdivision", pattern=re.compile(r"\d{1,3}")),
        LevelCodeFormat(level="group", pattern=re.compile(r"\d{1,4}")),
        LevelCodeFormat(level="family", pattern=re.compile(r"\d{1,4}")),
        LevelCodeFormat(
            level="occupation",
            allow_dotted=True,
            pattern=re.compile(r"\d{1,4}(?:\.\d+)*"),
        ),
    ),
    prefix_edges=NCO_2015.prefix_edges,
    header_code=NCO_2015.header_code,
    header_definition=NCO_2015.header_definition,
    residual_profile_id=NCO_2015.residual_profile_id,
    weights=NCO_2015.weights,
    level_auto=NCO_2015.level_auto,
    column_heuristic=NCO_2015.column_heuristic,
    concordance_filename=NCO_2015.concordance_filename,
    # Official NCO leaf count is whatever is in the bundled CSV (no published discrepancy gate).
    expected_leaf_count=None,
)

# NIC Section alphabets differ by year documentation; keep separate.
_NIC_2008_SECTIONS = "ABCDEFGHIJKLMNOPQRSTU"  # 21 sections in NIC-2008
_NIC_2025_SECTIONS = "ABCDEFGHIJKLMNOPQRSTUV"  # 22 sections in NIC-2025

# Generic depth-band weights for NIC (not NCO key-name inheritance).
# Revert class/group (pre-2026-12-14 @k trial): semantic=0.15, lexical=0.35, rerank=0.35
# Trial: less semantic / more lexical so manufacture titles beat gym/ship embedding hits.
_NIC_WEIGHTS = {
    "subclass": {
        "semantic": 0.30, "rerank": 0.30, "lexical": 0.15,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "class": {
        "semantic": 0.08, "rerank": 0.35, "lexical": 0.42,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "group": {
        "semantic": 0.08, "rerank": 0.35, "lexical": 0.42,
        "alias": 0.00, "context": 0.10, "hierarchy": 0.05,
    },
    "division": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
    "section": {
        "semantic": 0.10, "rerank": 0.40, "lexical": 0.40,
        "alias": 0.00, "context": 0.05, "hierarchy": 0.05,
    },
}
_NIC_LEVEL_AUTO = {
    "subclass": 0.90,
    "class": 0.80,
    "group": 0.82,
    "division": 0.84,
    "section": 0.86,
}

# NIC Suggest chip floors (display only; below level_auto auto-fill bars).
_NIC_LEVEL_SUGGEST = {
    "division": 0.55,
    "group": 0.70,
    "class": 0.5,
    "subclass": 0.440,
}

NIC_2008 = StandardHierarchyConfig(
    id="nic_2008",
    display_name="NIC 2008",
    levels=("section", "division", "group", "class", "subclass"),
    leaf_level="subclass",
    code_formats=(
        LevelCodeFormat(level="section", letter_alphabet=_NIC_2008_SECTIONS),
        LevelCodeFormat(level="division", digit_width=2),
        LevelCodeFormat(level="group", digit_width=3),
        LevelCodeFormat(level="class", digit_width=4),
        LevelCodeFormat(level="subclass", digit_width=5),
    ),
    prefix_edges=frozenset({
        ("division", "group"),
        ("group", "class"),
        ("class", "subclass"),
        # section → division is NOT a prefix edge
    }),
    header_code="NIC 2008 codes",
    header_definition="NIC 2008 definition",
    residual_profile_id=RESIDUAL_NIC_INDUSTRY,
    weights=_NIC_WEIGHTS,
    level_auto=_NIC_LEVEL_AUTO,
    column_heuristic="industry",
    concordance_filename="nic_2008_concordance.csv",
    hierarchy_nodes_filename="nic_2008_hierarchy_nodes.json",
    # Known discrepancy vs introductory published counts — warning only.
    expected_leaf_count=1304,
    level_suggest=dict(_NIC_LEVEL_SUGGEST),
)

NIC_2025 = StandardHierarchyConfig(
    id="nic_2025",
    display_name="NIC 2025",
    levels=("section", "division", "group", "class", "subclass"),
    leaf_level="subclass",
    code_formats=(
        LevelCodeFormat(level="section", letter_alphabet=_NIC_2025_SECTIONS),
        LevelCodeFormat(level="division", digit_width=2),
        LevelCodeFormat(level="group", digit_width=3),
        LevelCodeFormat(level="class", digit_width=4),
        LevelCodeFormat(level="subclass", digit_width=6),
    ),
    prefix_edges=frozenset({
        ("division", "group"),
        ("group", "class"),
        ("class", "subclass"),
    }),
    header_code="NIC 2025 codes",
    header_definition="NIC 2025 definition",
    residual_profile_id=RESIDUAL_NIC_INDUSTRY,
    weights=_NIC_WEIGHTS,
    level_auto=_NIC_LEVEL_AUTO,
    column_heuristic="industry",
    concordance_filename="nic_2025_concordance.csv",
    hierarchy_nodes_filename="nic_2025_hierarchy_nodes.json",
    # Authoritative extract from repo-root NIC_2025.csv (unique subclass codes).
    expected_leaf_count=1886,
    level_suggest=dict(_NIC_LEVEL_SUGGEST),
)

_REGISTRY: dict[str, StandardHierarchyConfig] = {
    NCO_2015.id: NCO_2015,
    NIC_2008.id: NIC_2008,
    NIC_2025.id: NIC_2025,
}

_BY_DISPLAY: dict[str, StandardHierarchyConfig] = {
    c.display_name.lower(): c for c in _REGISTRY.values()
}


def get_config(config_key: str | None) -> Optional[StandardHierarchyConfig]:
    if not config_key:
        return None
    key = str(config_key).strip()
    if key in _REGISTRY:
        return _REGISTRY[key]
    return _BY_DISPLAY.get(key.lower())


def config_for_standard_name(name: str | None) -> Optional[StandardHierarchyConfig]:
    return get_config(name)


def all_bundled_configs() -> Tuple[StandardHierarchyConfig, ...]:
    return (NCO_2015, NIC_2008, NIC_2025)


def looks_like_code(value, config: StandardHierarchyConfig) -> bool:
    return config.looks_like_code(value)


def validate_code(level: LevelKey, code: str, config: StandardHierarchyConfig) -> bool:
    return config.validate_code(level, code)


def infer_level(code: str, config: StandardHierarchyConfig) -> Optional[LevelKey]:
    return config.infer_level(code)
