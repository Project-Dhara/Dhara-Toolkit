"""NIC-only Suggest retrieval ablation (env-gated).

Controlled by ``DHARA_NIC_RETRIEVAL_ABLATION``. Applies only when the active
matching standard is ``nic_2008`` or ``nic_2025``; NCO and unset env keep hybrid.
"""

from __future__ import annotations

import logging
import os

logger = logging.getLogger(__name__)

_ENV_KEY = "DHARA_NIC_RETRIEVAL_ABLATION"

VALID_MODES = frozenset({
    "hybrid",
    "embedding_only",
    "fuzzy_only",
    "bm25_only",
    "fuzzy_bm25",
})

_LEXICAL_ONLY = frozenset({"fuzzy_only", "bm25_only", "fuzzy_bm25"})


def nic_retrieval_ablation_raw() -> str:
    """Configured mode from env (may be invalid)."""
    return (os.environ.get(_ENV_KEY) or "").strip().lower() or "hybrid"


def nic_retrieval_ablation() -> str:
    """Normalized ablation mode; invalid values log a warning and return ``hybrid``."""
    mode = nic_retrieval_ablation_raw()
    if mode in VALID_MODES:
        return mode
    if mode and mode != "hybrid":
        logger.warning(
            "Invalid %s=%r — treating as hybrid. Valid: %s",
            _ENV_KEY,
            mode,
            ", ".join(sorted(VALID_MODES - {"hybrid"})),
        )
    return "hybrid"


def ablation_applies_to_active_standard() -> bool:
    """True when env names a non-hybrid mode and the active config is NIC."""
    mode = nic_retrieval_ablation()
    if mode == "hybrid":
        return False
    try:
        from app.services.classification.nco_matching import get_active_config

        sid = str(getattr(get_active_config(), "id", "") or "").strip().lower()
    except Exception:
        return False
    return sid.startswith("nic_")


def effective_retrieval_ablation() -> str:
    """Mode used for retrieval/dumps: ``hybrid`` when ablation does not apply."""
    mode = nic_retrieval_ablation()
    if mode == "hybrid":
        return "hybrid"
    return mode if ablation_applies_to_active_standard() else "hybrid"


def ablation_active_for_matching() -> bool:
    return effective_retrieval_ablation() != "hybrid"


def use_fuzzy_retrieval(mode: str) -> bool:
    return mode in ("hybrid", "fuzzy_only", "fuzzy_bm25")


def use_bm25_retrieval(mode: str) -> bool:
    return mode in ("hybrid", "bm25_only", "fuzzy_bm25")


def use_phrase_bm25_retrieval(mode: str) -> bool:
    return mode == "hybrid"


def use_semantic_retrieval(mode: str) -> bool:
    return mode in ("hybrid", "embedding_only")


def skip_semantic_score_fill(mode: str) -> bool:
    """Lexical-only ablations should not load the embedder to fill shortlist cosines."""
    return mode in _LEXICAL_ONLY