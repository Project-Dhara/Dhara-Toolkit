"""Domain prototypes for Classify chip prioritization / metadata.

Domain scores prioritize which catalogues to probe first and supply
``domain_key`` metadata. They must never be the sole gate for which
catalogues can qualify — verify-all keyword merge owns that.
"""
from __future__ import annotations

import hashlib
import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

from app.services.classification import probe_knobs

_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Soft domain groups → candidate standard config ids (bundled).
DOMAIN_STANDARD_IDS: Dict[str, Tuple[str, ...]] = {
    "occupation": ("nco_2015",),
    "industry": ("nic_2008", "nic_2025"),
}

# Short exemplars + lexicon tokens used when EmbeddingGemma is unavailable.
_DOMAIN_EXEMPLARS: Dict[str, Tuple[str, ...]] = {
    "occupation": (
        "teacher", "nurse", "clerk", "engineer", "driver", "carpenter",
        "accountant", "manager", "farmer", "labourer", "police", "doctor",
        "occupation", "job title", "worker", "employee role",
    ),
    "industry": (
        "growing of wheat", "manufacture of textiles", "retail trade",
        "construction of buildings", "financial services", "mining of coal",
        "agriculture", "manufacturing", "wholesale", "business activity",
        "economic activity", "industry", "sector of activity",
    ),
}

_DOMAIN_LEXICON: Dict[str, frozenset] = {
    "occupation": frozenset({
        "job", "jobs", "occupation", "occupations", "worker", "workers",
        "employee", "staff", "profession", "trade", "role", "designation",
        "teacher", "nurse", "clerk", "driver", "labourer", "laborer",
    }),
    "industry": frozenset({
        "industry", "industries", "activity", "activities", "sector",
        "manufacture", "manufacturing", "growing", "agriculture", "mining",
        "construction", "retail", "wholesale", "services", "nic", "economic",
        "business", "enterprise",
    }),
}

_DOMAIN_CONFIG_VERSION = "domain_prototypes_v1"


@dataclass(frozen=True)
class DomainScore:
    domain_key: Optional[str]
    confidence: str  # "strong" | "weak" | "inconclusive"
    scores: Dict[str, float]
    candidate_standard_ids: Tuple[str, ...]


def domain_config_version() -> str:
    return _DOMAIN_CONFIG_VERSION


def _tokens(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(str(text or "").lower()))


def _normalize(text: str) -> str:
    return " ".join(_TOKEN_RE.findall(str(text or "").lower()))


def _lexical_score(sample: Sequence[str], domain_key: str) -> float:
    exemplars = _DOMAIN_EXEMPLARS.get(domain_key) or ()
    lexicon = _DOMAIN_LEXICON.get(domain_key) or frozenset()
    if not sample:
        return 0.0
    from difflib import SequenceMatcher

    hits = 0.0
    for value in sample:
        norm = _normalize(value)
        if not norm:
            continue
        toks = _tokens(value)
        lex_hit = 1.0 if toks & lexicon else 0.0
        best = 0.0
        for ex in exemplars:
            ex_n = _normalize(ex)
            if not ex_n:
                continue
            if norm == ex_n or ex_n in norm or norm in ex_n:
                best = 1.0
                break
            best = max(best, SequenceMatcher(None, norm, ex_n).ratio())
        hits += max(best, lex_hit * 0.85)
    return hits / max(len(sample), 1)


def _try_embedding_scores(sample: Sequence[str]) -> Optional[Dict[str, float]]:
    """Optional EmbeddingGemma cosine vs in-memory exemplar means.

    Returns None when embedder is unavailable so callers fall back to lexical.
    Never builds full catalogue embedding indexes.
    """
    try:
        from app.services.classification import nco_embedder
        from app.services.classification.nco_embedder import query_text_for_encode
    except Exception:
        return None
    try:
        # Never force-load EmbeddingGemma during Classify chip probing.
        model = getattr(nco_embedder, "_EMBEDDER", None)
        if model is None:
            return None
        texts = [query_text_for_encode(_normalize(s)) for s in sample if _normalize(s)]
        if not texts:
            return None
        sample_vecs = model.encode(texts, normalize_embeddings=True)
        scores: Dict[str, float] = {}
        for domain_key, exemplars in _DOMAIN_EXEMPLARS.items():
            ex_texts = [query_text_for_encode(e) for e in exemplars]
            ex_vecs = model.encode(ex_texts, normalize_embeddings=True)
            if ex_vecs is None or len(ex_vecs) == 0:
                continue
            proto = [float(x) for x in (sum(ex_vecs) / len(ex_vecs))]
            p_norm = math.sqrt(sum(x * x for x in proto)) or 1.0
            sims = []
            for sv in sample_vecs:
                s_list = [float(x) for x in sv]
                s_norm = math.sqrt(sum(x * x for x in s_list)) or 1.0
                dot = sum(a * b for a, b in zip(s_list, proto))
                sims.append(dot / (s_norm * p_norm))
            scores[domain_key] = sum(sims) / max(len(sims), 1)
        return scores or None
    except Exception:
        return None


def score_domains(sample_values: Sequence[str]) -> DomainScore:
    """Score occupation vs industry for a stratified sample of column values."""
    sample = [str(v).strip() for v in (sample_values or []) if str(v).strip()]
    emb = _try_embedding_scores(sample) if sample else None
    scores: Dict[str, float] = {}
    for key in DOMAIN_STANDARD_IDS:
        lex = _lexical_score(sample, key)
        if emb and key in emb:
            # Blend lightly; embeddings never gate alone.
            scores[key] = 0.45 * lex + 0.55 * max(0.0, float(emb[key]))
        else:
            scores[key] = lex

    ranked = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)
    if not ranked or not sample:
        return DomainScore(
            domain_key=None,
            confidence="inconclusive",
            scores=scores,
            candidate_standard_ids=(),
        )

    top_key, top_score = ranked[0]
    second = ranked[1][1] if len(ranked) > 1 else 0.0
    strong_min = probe_knobs.domain_strong_min_score()
    margin = probe_knobs.domain_strong_margin()
    if top_score >= strong_min and (top_score - second) >= margin:
        return DomainScore(
            domain_key=top_key,
            confidence="strong",
            scores=scores,
            candidate_standard_ids=DOMAIN_STANDARD_IDS.get(top_key, ()),
        )
    if top_score >= strong_min * 0.7:
        return DomainScore(
            domain_key=top_key,
            confidence="weak",
            scores=scores,
            candidate_standard_ids=DOMAIN_STANDARD_IDS.get(top_key, ()),
        )
    return DomainScore(
        domain_key=None,
        confidence="inconclusive",
        scores=scores,
        candidate_standard_ids=(),
    )


def embedding_model_id() -> str:
    """Stable id for cache keys (domain stage)."""
    import os
    mid = (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip()
    if mid:
        return mid
    return "lexical_only"


def domain_stage_fingerprint() -> str:
    payload = f"{_DOMAIN_CONFIG_VERSION}|{embedding_model_id()}"
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()[:12]
