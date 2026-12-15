"""NIC principal-activity detection (precision-first).

Diagnostic only for v1: used to label scored candidates and to gate NIC
primary selection on clear activity conflicts. Does not change combined scores.
"""

from __future__ import annotations

import re
from typing import Any

# Longest-first leading phrases → family. Bare "production of" is intentionally
# omitted from the default map (ambiguous); see _match_leading_phrase.
_LEADING_PHRASES: tuple[tuple[str, str], ...] = (
    ("wholesale of", "wholesale"),
    ("wholesale", "wholesale"),
    ("retail sale of", "retail"),
    ("retail of", "retail"),
    ("growing of", "agriculture"),
    ("cultivation of", "agriculture"),
    ("harvesting of", "agriculture"),
    ("growing", "agriculture"),
    ("cultivation", "agriculture"),
    ("harvesting", "agriculture"),
    ("manufacture of", "manufacturing"),
    ("manufacturing of", "manufacturing"),
    ("manufacture", "manufacturing"),
    ("manufacturing", "manufacturing"),
    ("repair of", "services"),
    ("repairing of", "services"),
    ("repair", "services"),
    ("dairy farming", "animal_husbandry"),
    ("raising of", "animal_husbandry"),
    ("raising", "animal_husbandry"),
)

_CLAUSE_SPLIT = re.compile(r"\s*(?:;|/|\band\b)\s*", re.I)

# Only map "production of …" when object tokens clearly imply manufacturing.
_PRODUCTION_MANUFACTURING_HINTS = frozenset(
    {
        "biscuit",
        "biscuits",
        "cookie",
        "cookies",
        "bread",
        "machinery",
        "machine",
        "machines",
        "equipment",
        "garment",
        "garments",
        "textile",
        "textiles",
        "cement",
        "steel",
        "plastic",
        "chemical",
        "chemicals",
        "pharmaceutical",
        "pharmaceuticals",
        "medicine",
        "medicines",
        "furniture",
        "footwear",
        "tyre",
        "tyres",
        "paint",
        "paints",
        "soap",
        "soaps",
    }
)

_KNOWN = frozenset(
    {
        "wholesale",
        "retail",
        "agriculture",
        "manufacturing",
        "services",
        "animal_husbandry",
    }
)


def _normalize_activity_text(text: str) -> str:
    s = (text or "").lower()
    s = re.sub(r"[^\w\s]+", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s


def _match_leading_phrase(norm: str) -> str | None:
    """Return family if ``norm`` starts with a known activity phrase."""
    if not norm:
        return None
    for phrase, family in _LEADING_PHRASES:
        if norm == phrase or norm.startswith(phrase + " "):
            return family
    # Ambiguous production: manufacture only with clear collocates; else unknown.
    if norm == "production of" or norm.startswith("production of "):
        rest = norm[len("production of") :].strip()
        tokens = set(rest.split())
        if tokens & _PRODUCTION_MANUFACTURING_HINTS:
            return "manufacturing"
        return None
    return None


def _is_independent_principal_clause(clause: str, family: str) -> bool:
    """True when a post-and/; clause is itself a principal activity head.

    Bare commodity words like trailing \"harvesting\" after \"cultivation and\"
    must not count as a second principal head.
    """
    if not clause or not family:
        return False
    # Multi-word fixed heads (e.g. dairy farming) always count.
    if clause == "dairy farming" or clause.startswith("dairy farming "):
        return True
    # Require an \"X of …\" shape so commodity fragments are ignored.
    for phrase, fam in _LEADING_PHRASES:
        if fam != family:
            continue
        if phrase.endswith(" of") and (clause == phrase or clause.startswith(phrase + " ")):
            return True
        if phrase in {"wholesale", "retail", "manufacture", "manufacturing", "repair"} and (
            clause == phrase or clause.startswith(phrase + " ")
        ):
            # Standalone sector word at clause start (Wholesale … / Repair …).
            return True
    return False


def extract_principal_activity(text: str) -> str:
    """Leading-phrase principal activity family, or ``unknown`` / ``mixed``.

    Precision over coverage: prefer ``unknown`` to a confident wrong label.
    ``mixed`` only when two clause-leading heads resolve to different known families.
    """
    norm = _normalize_activity_text(text)
    if not norm:
        return "unknown"

    leading = _match_leading_phrase(norm)

    parts = [p.strip() for p in _CLAUSE_SPLIT.split(norm) if p and p.strip()]
    clause_families: list[str] = []
    for i, part in enumerate(parts):
        fam = _match_leading_phrase(part)
        if not fam:
            continue
        if i == 0 or _is_independent_principal_clause(part, fam):
            if fam not in clause_families:
                clause_families.append(fam)

    if len(clause_families) >= 2:
        return "mixed"
    if leading:
        return leading
    if len(clause_families) == 1:
        return clause_families[0]
    return "unknown"


def align_activities(query_activity: str, candidate_activity: str) -> tuple[float, str]:
    """Return ``(activity_alignment, activity_status)``."""
    q = (query_activity or "unknown").strip().lower() or "unknown"
    c = (candidate_activity or "unknown").strip().lower() or "unknown"

    if q == "mixed" or c == "mixed":
        return 0.0, "mixed"
    if q == "unknown" or c == "unknown" or q not in _KNOWN or c not in _KNOWN:
        return 0.0, "unknown"
    if q == c:
        return 1.0, "match"
    return -1.0, "conflict"


def activity_fields_for_pair(query_text: str, candidate_title: str) -> dict[str, Any]:
    """Diagnostic fields for one query/candidate pair (not scoring signals)."""
    q_act = extract_principal_activity(query_text)
    c_act = extract_principal_activity(candidate_title)
    alignment, status = align_activities(q_act, c_act)
    return {
        "activity_query": q_act,
        "activity_candidate": c_act,
        "activity_alignment": alignment,
        "activity_status": status,
    }
