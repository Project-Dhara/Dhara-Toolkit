"""Structural vs domain residual detection for classification standards.

Structural markers (n.e.c., generic other/misc title patterns) are shared.
Domain lexicons are per ResidualProfile — NCO keeps occupation vocabulary;
NIC uses industry residual only (no worker/job assumptions).
"""
from __future__ import annotations

import re
from typing import Optional

from app.services.classification.standard_config import (
    RESIDUAL_NCO,
    RESIDUAL_NIC_INDUSTRY,
    ResidualProfile,
    StandardHierarchyConfig,
)

# --- Structural (taxonomy-neutral) ---
_NEC_PHRASE_RE = re.compile(r"\bnot elsewhere classified\b", re.I)
_NEC_INITIALS_RE = re.compile(r"\bn[\s.]*e[\s.]*c\b", re.I)
_STRUCTURAL_TITLE_START = re.compile(r"^other\b", re.I)
_STRUCTURAL_TITLE_TAIL = re.compile(r",\s*others?\b", re.I)
_STRUCTURAL_INPUT_MARKERS = frozenset({
    "other", "others", "nec", "elsewhere", "misc", "miscellaneous",
})
_STRUCTURAL_RESIDUAL_LABELS = frozenset({
    "other",
    "others",
    "misc",
    "miscellaneous",
    "residual",
    "remaining",
    "rest",
    "not elsewhere classified",
    "nec",
    "n.e.c.",
    "n e c",
})

# Shared classify aggregate labels. NCO residual skip and the LGD eligible
# sample both use this set so the two probes cannot drift. LGD also drops
# ``India`` separately; that label is not added here, so NCO scoring stays
# unchanged. NIC keeps an empty aggregate set.
CLASSIFY_AGGREGATE_LABELS = frozenset({
    "all",
    "total",
    "grand total",
    "sub total",
    "subtotal",
    "overall",
    "sum",
    "all occupations",
    "all categories",
    "all workers",
    "total workers",
    "total occupations",
})
_NCO_AGGREGATE_LABELS = CLASSIFY_AGGREGATE_LABELS
_NCO_RESIDUAL_LABELS = frozenset({
    "other",
    "others",
    "other not stated",
    "others not stated",
    "not stated",
    "not reported",
    "not available",
    "not known",
    "not specified",
    "not classified",
    "not ascertained",
    "not mentioned",
    "not applicable",
    "unclassified",
    "unknown",
    "n a",
    "na",
    "n r",
    "nr",
    "n s",
    "ns",
    "misc",
    "miscellaneous",
    "residual",
    "remaining",
    "rest",
    "others specify",
    "other specify",
    "not elsewhere classified",
    "nec",
})
_NCO_RESIDUAL_TOKENS = frozenset({
    "other", "others", "misc", "miscellaneous", "residual", "remaining", "rest",
    "unknown", "na", "nr", "ns", "nec", "n", "a", "r", "s",
    "not", "stated", "reported", "available", "known", "specified",
    "classified", "elsewhere", "specify", "mentioned", "applicable",
    "ascertained", "response", "unclassified",
    "worker", "workers", "related", "support",
})
_NCO_DOMAIN_STOP = frozenset({
    "worker", "workers", "related", "support",
})

# --- NIC industry domain (no occupation vocabulary) ---
_NIC_RESIDUAL_LABELS = frozenset({
    "other",
    "others",
    "misc",
    "miscellaneous",
    "residual",
    "not elsewhere classified",
    "nec",
    "n.e.c.",
})
_NIC_RESIDUAL_TOKENS = frozenset({
    "other", "others", "misc", "miscellaneous", "residual",
    "nec", "elsewhere", "classified", "not",
})

NCO_RESIDUAL = ResidualProfile(
    id=RESIDUAL_NCO,
    use_structural=True,
    domain_residual_labels=_NCO_RESIDUAL_LABELS,
    domain_residual_tokens=_NCO_RESIDUAL_TOKENS,
    domain_aggregate_labels=_NCO_AGGREGATE_LABELS,
    not_classifiable_on_residual_input=True,
    domain_stop_tokens=_NCO_DOMAIN_STOP,
)

NIC_INDUSTRY_RESIDUAL = ResidualProfile(
    id=RESIDUAL_NIC_INDUSTRY,
    use_structural=True,
    domain_residual_labels=_NIC_RESIDUAL_LABELS,
    domain_residual_tokens=_NIC_RESIDUAL_TOKENS,
    domain_aggregate_labels=frozenset(),  # no occupation aggregates
    not_classifiable_on_residual_input=False,
    domain_stop_tokens=frozenset(),  # no worker/job stop assumptions
)

_PROFILES = {
    RESIDUAL_NCO: NCO_RESIDUAL,
    RESIDUAL_NIC_INDUSTRY: NIC_INDUSTRY_RESIDUAL,
}


def get_residual_profile(
    config_or_id: StandardHierarchyConfig | str | None,
) -> ResidualProfile:
    if isinstance(config_or_id, StandardHierarchyConfig):
        pid = config_or_id.residual_profile_id
    else:
        pid = config_or_id or RESIDUAL_NCO
    return _PROFILES.get(pid, NCO_RESIDUAL)


def normalize_for_residual(text: str) -> str:
    s = re.sub(r"[^a-z0-9\s]", " ", (text or "").lower())
    s = re.sub(r"\s+", " ", s).strip()
    s = _NEC_PHRASE_RE.sub("nec", s)
    s = _NEC_INITIALS_RE.sub("nec", s)
    return s


def title_is_structural_residual(title: str) -> bool:
    """Official residual bucket titles: Other …, …, Other(s), NEC / n.e.c."""
    raw = (title or "").strip()
    if not raw:
        return False
    if _STRUCTURAL_TITLE_START.search(raw) or _STRUCTURAL_TITLE_TAIL.search(raw):
        return True
    norm = normalize_for_residual(raw)
    tokens = set(norm.split())
    if "nec" in tokens:
        return True
    return False


def label_has_structural_residual_marker(text: str) -> bool:
    norm = normalize_for_residual(text)
    tokens = set(norm.split())
    return bool(tokens & _STRUCTURAL_INPUT_MARKERS)


def is_aggregate_label(text: str, profile: ResidualProfile) -> bool:
    norm = normalize_for_residual(text)
    if not norm:
        return False
    if norm in profile.domain_aggregate_labels:
        return True
    return False


def is_residual_input_label(text: str, profile: ResidualProfile) -> bool:
    """True for residual/non-response catch-alls under this profile."""
    norm = normalize_for_residual(text)
    if not norm:
        return False
    labels = set(_STRUCTURAL_RESIDUAL_LABELS if profile.use_structural else ())
    labels |= set(profile.domain_residual_labels)
    if norm in labels:
        return True
    tokens = norm.split()
    if not tokens:
        return False
    allowed = set(_STRUCTURAL_INPUT_MARKERS if profile.use_structural else ())
    allowed |= set(profile.domain_residual_tokens)
    # Pure residual vocabulary (no content words outside the allowed set).
    if all(t in allowed for t in tokens):
        return True
    return False


def title_is_residual(title: str, profile: ResidualProfile) -> bool:
    if title_is_structural_residual(title):
        return True
    # Domain: NCO also treated residual titles via structural patterns primarily.
    return False


def label_has_residual_marker(text: str, profile: ResidualProfile) -> bool:
    if profile.use_structural and label_has_structural_residual_marker(text):
        return True
    norm = normalize_for_residual(text)
    tokens = set(norm.split())
    return bool(tokens & set(profile.domain_residual_tokens))
