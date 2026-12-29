"""Curated LGD steward aliases not present in the official dump.

These are common short forms used in government tables. Each alias attaches to
one or more directory records by ``name_english`` match; multi-record aliases
surface as ambiguous candidates so the steward can pick (e.g. MCD → East /
North / South Delhi Municipal Corporation).

State/UT abbreviations live in ``STATE_ABBREV_ALIAS_RULES`` and are indexed
only into dedicated Directory maps (never general lookup / token_index).
"""

from __future__ import annotations

import re
from typing import Callable, Iterable, List, Sequence, Set, Tuple

NamePredicate = Callable[[str], bool]

# Kill switch for the whole state/UT abbreviation group (probe + matching).
ENABLE_STATE_ABBREV_ALIASES = True


def _fold(name: str) -> str:
    """Same folding as ``lgd_directory.normalize_name`` (avoid circular import)."""
    return re.sub(r"\s+", " ", str(name or "").strip().casefold())


def _exact(*targets: str) -> NamePredicate:
    folded = {_fold(t) for t in targets if t}
    return lambda name: _fold(name) in folded


def _contains(*needles: str) -> NamePredicate:
    folded = [_fold(n) for n in needles if n]
    return lambda name: any(n in _fold(name) for n in folded)


_MCD_CORPS = (
    "East Delhi Municipal Corporation",
    "North Delhi Municipal Corporation",
    "South Delhi Municipal Corporation",
)

# (alias display text, which official names it should attach to)
EXTRA_LGD_ALIAS_RULES: Sequence[Tuple[str, NamePredicate]] = (
    # New Delhi Municipal Council (not the same as N.D.M.C → North corp)
    ("NDMC", _exact("New Delhi Municipal Council")),
    # Cantonment short forms → Sub-District + Cantonment Board (user picks)
    ("Delhi cantt", _contains("Delhi Cantonment")),
    ("Delhi cant", _contains("Delhi Cantonment")),
    # Pre-trifurcation MCD wording → East / North / South (user picks)
    ("MCD", _exact(*_MCD_CORPS)),
    ("M.C.D.", _exact(*_MCD_CORPS)),
    (
        "Municipal Corporation of Delhi",
        _exact(*_MCD_CORPS),
    ),
    # Table10.4-style dotted / compact forms for the three corporations
    ("E.D.M.C", _exact("East Delhi Municipal Corporation")),
    ("EDMC", _exact("East Delhi Municipal Corporation")),
    ("S.D.M.C", _exact("South Delhi Municipal Corporation")),
    ("SDMC", _exact("South Delhi Municipal Corporation")),
    ("N.D.M.C", _exact("North Delhi Municipal Corporation")),
    # Former names of States/UTs.
    ("Uttaranchal", _exact("Uttarakhand")),
    ("Orissa", _exact("Odisha")),
    ("Pondicherry", _exact("Puducherry")),
    # Former names of renamed districts (LGD lists only the current name).
    # Each attaches to every record carrying the current name, so "Mysore"
    # is as ambiguous as "Mysuru" (district, sub-district, city) and the
    # column decides. Split districts attach to each part.
    ("Bangalore", _exact("Bengaluru Urban")),
    ("Bangalore Urban", _exact("Bengaluru Urban")),
    ("Bangalore Rural", _exact("Bengaluru Rural")),
    ("Mysore", _exact("Mysuru")),
    ("Belgaum", _exact("Belagavi")),
    ("Gulbarga", _exact("Kalaburagi")),
    ("Bijapur", _exact("Vijayapura")),
    ("Shimoga", _exact("Shivamogga")),
    ("Tumkur", _exact("Tumakuru")),
    ("Bellary", _exact("Ballari")),
    ("Chikmagalur", _exact("Chikkamagaluru")),
    ("Mangalore", _exact("Mangaluru")),
    ("Gurgaon", _exact("Gurugram")),
    ("Mewat", _exact("Nuh")),
    ("Allahabad", _exact("Prayagraj")),
    ("Faizabad", _exact("Ayodhya")),
    ("Sant Ravidas Nagar", _exact("Bhadohi")),
    ("Kanshiram Nagar", _exact("Kasganj")),
    ("Calcutta", _exact("Kolkata")),
    ("Burdwan", _exact("Purba Bardhaman", "Paschim Bardhaman")),
    ("Bardhaman", _exact("Purba Bardhaman", "Paschim Bardhaman")),
    ("Midnapore", _exact("Purba Medinipur", "Paschim Medinipur")),
    ("Medinipur", _exact("Purba Medinipur", "Paschim Medinipur")),
    ("Hugli", _exact("Hooghly")),
)

# ---------------------------------------------------------------------------
# State / UT abbreviations (vehicle / common DES forms)
#
# Prefer current vehicle codes where ISO 3166-2 differs:
#   OD not OR, CG not CT, TG not TS, KA not KN, UK not UA.
# Explicitly skipped in v1 (ambiguous or non-1:1):
#   OR, CH, KN, UA, CT, TS, DH, DD, DNH
#   (no abbrev for Chandigarh or Dadra/Daman/Diu merged UT)
# Dotted forms (T.N.) are not separate aliases — compact_name maps them to TN.
# ---------------------------------------------------------------------------
STATE_ABBREV_ALIAS_RULES: Sequence[Tuple[str, NamePredicate]] = (
    ("AN", _exact("Andaman And Nicobar Islands")),
    ("AP", _exact("Andhra Pradesh")),
    ("AR", _exact("Arunachal Pradesh")),
    ("AS", _exact("Assam")),
    ("BR", _exact("Bihar")),
    ("CG", _exact("Chhattisgarh")),
    ("DL", _exact("Delhi")),
    ("GA", _exact("Goa")),
    ("GJ", _exact("Gujarat")),
    ("HP", _exact("Himachal Pradesh")),
    ("HR", _exact("Haryana")),
    ("JH", _exact("Jharkhand")),
    ("JK", _exact("Jammu And Kashmir")),
    ("KA", _exact("Karnataka")),
    ("KL", _exact("Kerala")),
    ("LA", _exact("Ladakh")),
    ("LD", _exact("Lakshadweep")),
    ("MH", _exact("Maharashtra")),
    ("ML", _exact("Meghalaya")),
    ("MN", _exact("Manipur")),
    ("MP", _exact("Madhya Pradesh")),
    ("MZ", _exact("Mizoram")),
    ("NL", _exact("Nagaland")),
    ("OD", _exact("Odisha")),
    ("PB", _exact("Punjab")),
    ("PY", _exact("Puducherry")),
    ("RJ", _exact("Rajasthan")),
    ("SK", _exact("Sikkim")),
    ("TG", _exact("Telangana")),
    ("TN", _exact("Tamil Nadu")),
    ("TR", _exact("Tripura")),
    ("UK", _exact("Uttarakhand")),
    ("UP", _exact("Uttar Pradesh")),
    ("WB", _exact("West Bengal")),
)

# Tokens that must not gain abbrev-path autofill (skipped / ambiguous codes).
SKIPPED_STATE_ABBREV_TOKENS: frozenset[str] = frozenset(
    {
        "or",
        "ch",
        "kn",
        "ua",
        "ct",
        "ts",
        "dh",
        "dd",
        "dnh",
    }
)


def aliases_for_name(name_english: str) -> List[str]:
    """Return curated alias strings that should index onto this official name."""
    out: List[str] = []
    seen: set[str] = set()
    for alias, matches in EXTRA_LGD_ALIAS_RULES:
        if not matches(name_english or ""):
            continue
        folded = _fold(alias)
        if not folded or folded in seen:
            continue
        seen.add(folded)
        out.append(alias)
    return out


def iter_extra_alias_attachments(
    entities: Iterable[dict],
) -> List[Tuple[dict, str]]:
    """Pairs of (record, alias_text) to index after the hierarchy walk."""
    pairs: List[Tuple[dict, str]] = []
    for record in entities:
        name = str(record.get("name_english") or "")
        for alias in aliases_for_name(name):
            pairs.append((record, alias))
    return pairs


def state_abbrev_aliases_for_name(name_english: str) -> List[str]:
    """Return state/UT abbreviation strings for this official name (if enabled)."""
    if not ENABLE_STATE_ABBREV_ALIASES:
        return []
    out: List[str] = []
    seen: set[str] = set()
    for alias, matches in STATE_ABBREV_ALIAS_RULES:
        if not matches(name_english or ""):
            continue
        folded = _fold(alias)
        if not folded or folded in seen:
            continue
        seen.add(folded)
        out.append(alias)
    return out


def iter_state_abbrev_attachments(
    entities: Iterable[dict],
) -> List[Tuple[dict, str]]:
    """Pairs of (state record, abbrev) for dedicated abbrev-map indexing."""
    if not ENABLE_STATE_ABBREV_ALIASES:
        return []
    pairs: List[Tuple[dict, str]] = []
    for record in entities:
        if str(record.get("entity_type") or "") != "state":
            continue
        name = str(record.get("name_english") or "")
        for alias in state_abbrev_aliases_for_name(name):
            pairs.append((record, alias))
    return pairs


def state_abbrev_token_set() -> Set[str]:
    """Folded/compact forms of shipped state abbrevs for probe coverage."""
    if not ENABLE_STATE_ABBREV_ALIASES:
        return set()
    tokens: set[str] = set()
    for alias, _matches in STATE_ABBREV_ALIAS_RULES:
        folded = _fold(alias)
        if folded:
            tokens.add(folded)
            # compact of a 2-letter alias is itself; keep for dotted callers
            compact = re.sub(r"[^a-z0-9]+", "", folded)
            if compact:
                tokens.add(compact)
    return tokens


__all__ = [
    "ENABLE_STATE_ABBREV_ALIASES",
    "EXTRA_LGD_ALIAS_RULES",
    "SKIPPED_STATE_ABBREV_TOKENS",
    "STATE_ABBREV_ALIAS_RULES",
    "aliases_for_name",
    "iter_extra_alias_attachments",
    "iter_state_abbrev_attachments",
    "state_abbrev_aliases_for_name",
    "state_abbrev_token_set",
]
