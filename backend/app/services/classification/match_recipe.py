"""Immutable per-request matching recipe.

Captured once at a public match entry after the working set is loaded.
Internal match functions take this object and do not re-read the process
standard or retrieval environment.
"""
from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any, Mapping, Optional


def _freeze_weights(table: Mapping[str, Any] | None) -> Mapping[str, Mapping[str, float]]:
    frozen = {}
    for level, weights in (table or {}).items():
        if not isinstance(weights, Mapping):
            continue
        frozen[str(level)] = MappingProxyType({str(k): float(v) for k, v in weights.items()})
    return MappingProxyType(frozen)


def _freeze_leaf(weights: Mapping[str, Any] | None) -> Optional[Mapping[str, float]]:
    if not isinstance(weights, Mapping):
        return None
    return MappingProxyType({str(k): float(v) for k, v in weights.items()})


@dataclass(frozen=True)
class MatchRecipe:
    """Frozen decisions for one match request."""

    standard_id: Optional[str]
    config_key: str
    fuzzy_k: int
    bm25_k: int
    phrase_k: int
    semantic_k: int
    shortlist: int
    level_weights: Mapping[str, Mapping[str, float]]
    nic_leaf_weights: Optional[Mapping[str, float]]
    occupation_title_bonus: bool
    nic_filters: bool
    activity_conflict: bool
    suggest_chip_floors: bool
    retrieval_ablation: str
    suggest_config: Any

    @property
    def nic_active(self) -> bool:
        return self.config_key.startswith("nic_")


def capture_match_recipe() -> MatchRecipe:
    """Freeze the active standard's matching recipe.

    Retrieval sizes and the live weight table are the current shared values.
    Later split steps change only what this capture stores per standard.
    """
    from app.services.classification.nic_retrieval_ablation import nic_retrieval_ablation
    from app.services.classification.nic_scoring import (
        _class_weights_valid,
        nic_leaf_combine_weights,
    )
    from app.services.classification.nco_matching import get_active_config
    from app.services.classification.nco_pipeline import (
        _BM25_K,
        _FUZZY_K,
        _LEVEL_WEIGHTS,
        _NIC_SLOT_WEIGHTS,
        _NCO_BM25_K,
        _NCO_FUZZY_K,
        _NCO_PHRASE_K,
        _NCO_SEMANTIC_K,
        _NCO_SHORTLIST,
        _PHRASE_K,
        _SEMANTIC_K,
        _SHORTLIST,
    )

    config = get_active_config()
    config_key = str(getattr(config, "id", "") or "").strip() or "nco_2015"
    nic = config_key.startswith("nic_")
    leaf = None
    if nic:
        raw = nic_leaf_combine_weights()
        if raw is not None and _class_weights_valid(raw):
            leaf = dict(raw)
    ablation = nic_retrieval_ablation() if nic else "hybrid"
    if nic and ablation == "hybrid":
        ablation = "hybrid"
    elif not nic:
        ablation = "hybrid"
    else:
        # nic_retrieval_ablation already normalizes invalid modes to hybrid.
        ablation = ablation or "hybrid"
    return MatchRecipe(
        standard_id=config_key,
        config_key=config_key,
        fuzzy_k=int(_FUZZY_K if nic else _NCO_FUZZY_K),
        bm25_k=int(_BM25_K if nic else _NCO_BM25_K),
        phrase_k=int(_PHRASE_K if nic else _NCO_PHRASE_K),
        semantic_k=int(_SEMANTIC_K if nic else _NCO_SEMANTIC_K),
        shortlist=int(_SHORTLIST if nic else _NCO_SHORTLIST),
        level_weights=_freeze_weights(_NIC_SLOT_WEIGHTS if nic else _LEVEL_WEIGHTS),
        nic_leaf_weights=_freeze_leaf(leaf),
        occupation_title_bonus=not nic,
        nic_filters=nic,
        activity_conflict=nic,
        suggest_chip_floors=nic,
        retrieval_ablation=ablation if nic else "hybrid",
        suggest_config=config,
    )
