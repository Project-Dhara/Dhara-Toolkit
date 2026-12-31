"""Match classification values to LGD codes using the explorer Directory.search.

Same cascade as ``LGD and NCO/lgd_explorer.py`` / ``lgd_directory.Directory.search``:
code → exact name → normalized name → partial name → fuzzy name → similar name.
"""
from __future__ import annotations

import threading
from typing import Any, Dict, List, Optional

from app.services.classification.lgd_directory import Directory

_AUTO_FILL_KINDS = frozenset(
    {
        "code",
        "exact name",
        "normalized name",
        "partial name",
        "state abbrev",
    }
)
_REVIEW_KINDS = frozenset({"fuzzy name", "similar name"})

_directory: Optional[Directory] = None
_directory_lock = threading.Lock()
_directory_error: Optional[str] = None
# Directories already built, by (data version, state-abbrev flag). Loading
# every state takes tens of seconds, so a reset (tests toggle flags or point
# at other data) reuses a build of the same data instead of redoing it.
_built: Dict[tuple, Directory] = {}
_BUILT_MAX = 2


def reset_lgd_directory_cache() -> None:
    """Test helper — drop the process-wide index (a build of the same data is reused)."""
    global _directory, _directory_error
    with _directory_lock:
        _directory = None
        _directory_error = None


def _directory_key() -> tuple:
    from app.services.classification import lgd_aliases
    from app.services.classification.lgd_state_files import lgd_data_version

    return (lgd_data_version(), bool(lgd_aliases.ENABLE_STATE_ABBREV_ALIASES))


def get_lgd_directory() -> Directory:
    """Lazy-load and cache the hierarchy index (preload on first use)."""
    global _directory, _directory_error
    with _directory_lock:
        if _directory is not None:
            return _directory
        if _directory_error:
            raise FileNotFoundError(_directory_error)
        try:
            key = _directory_key()
            directory = _built.get(key)
            if directory is None:
                directory = Directory.load()
                while len(_built) >= _BUILT_MAX:
                    _built.pop(next(iter(_built)))
                _built[key] = directory
            _directory = directory
        except FileNotFoundError as exc:
            _directory_error = str(exc)
            raise
        return _directory


def warm_lgd_directory() -> None:
    """Build the directory ahead of the first request (run in a background thread)."""
    import logging
    import time

    started = time.monotonic()
    try:
        directory = get_lgd_directory()
    except Exception:  # noqa: BLE001 - the first request reports the real error
        logging.getLogger(__name__).exception("LGD directory warm-up failed")
        return
    logging.getLogger(__name__).info(
        "LGD directory ready: %d entities in %.1fs",
        len(directory.entities), time.monotonic() - started,
    )


def _candidate_from_hit(hit: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "code": hit.get("lgd_code"),
        "lgd_code": hit.get("lgd_code"),
        "title": hit.get("name_english"),
        "name_english": hit.get("name_english"),
        "entity_type": hit.get("entity_type"),
        "hierarchy": hit.get("hierarchy"),
        "hierarchy_parts": hit.get("hierarchy_parts"),
        "state_code": hit.get("state_code"),
        "path": hit.get("path") or [],
    }


def _unique_code_candidates(matches: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Dedupe search hits by LGD code (same place name, multiple directory codes)."""
    seen: set[str] = set()
    out: List[Dict[str, Any]] = []
    for hit in matches:
        code = str(hit.get("lgd_code") or "").strip()
        if not code or code in seen:
            continue
        seen.add(code)
        out.append(_candidate_from_hit(hit))
    return out


def _steward_match(search_result: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    matches = search_result.get("matches") or []
    if not matches:
        return None
    top = matches[0]
    kind = search_result.get("kind")
    code = top.get("lgd_code")
    title = top.get("name_english")
    candidates = _unique_code_candidates(matches)
    ambiguous = len(candidates) > 1
    # Single unique code keeps prior auto-fill rules; multiple codes need a pick.
    unique_state_fuzzy = (
        (not ambiguous)
        and kind in _REVIEW_KINDS
        and str(top.get("entity_type") or "") == "state"
        and bool(code)
    )
    # Unique state/UT fuzzy hits are safe to fill: only 36 nodes, and chip
    # keep still requires a unique state. Village/district fuzzy stays review.
    auto_fill = (not ambiguous) and bool(code) and (
        kind in _AUTO_FILL_KINDS or unique_state_fuzzy
    )
    needs_review = ambiguous or (kind in _REVIEW_KINDS and not unique_state_fuzzy) or not auto_fill
    if ambiguous:
        confidence = "medium"
    elif auto_fill:
        confidence = "high"
    elif kind in _REVIEW_KINDS:
        confidence = "medium"
    else:
        confidence = "low"
    return {
        "code": code,
        "title": title,
        "level": top.get("entity_type"),
        "entity_type": top.get("entity_type"),
        "lgd_code": code,
        "name_english": title,
        "aliases": top.get("aliases") or [],
        "hierarchy": top.get("hierarchy"),
        "hierarchy_parts": top.get("hierarchy_parts"),
        "state_code": top.get("state_code"),
        "kind": kind,
        "path": top.get("path") or [],
        "confidence": confidence,
        "auto_fill": auto_fill,
        "needs_manual_review": needs_review,
        "ambiguous": ambiguous,
        "candidate_count": len(candidates),
        "candidates": candidates,
        "source": "lgd",
        # Keep alternates for older clients; full list is ``candidates``.
        "alternates": candidates[1:6],
    }


def _under_delhi(rec: Dict[str, Any]) -> bool:
    parts = rec.get("hierarchy_parts") or {}
    if str(parts.get("state") or "").strip().casefold() == "delhi":
        return True
    hier = str(rec.get("hierarchy") or "").casefold()
    return "delhi(state)" in hier or hier.startswith("delhi")


def _steward_from_candidate(
    candidate: Dict[str, Any],
    *,
    kind: Optional[str],
) -> Dict[str, Any]:
    """Build a non-ambiguous steward match from one preferred candidate."""
    code = candidate.get("lgd_code") or candidate.get("code")
    title = candidate.get("name_english") or candidate.get("title")
    entity_type = candidate.get("entity_type")
    auto_fill = kind in _AUTO_FILL_KINDS and bool(code)
    return {
        "code": code,
        "title": title,
        "level": entity_type,
        "entity_type": entity_type,
        "lgd_code": code,
        "name_english": title,
        "aliases": candidate.get("aliases") or [],
        "hierarchy": candidate.get("hierarchy"),
        "hierarchy_parts": candidate.get("hierarchy_parts"),
        "state_code": candidate.get("state_code"),
        "kind": kind,
        "path": candidate.get("path") or [],
        "confidence": "high" if auto_fill else "medium",
        "auto_fill": auto_fill,
        "needs_manual_review": not auto_fill,
        "ambiguous": False,
        "candidate_count": 1,
        "candidates": [candidate],
        "source": "lgd",
        "alternates": [],
    }


def _prefer_delhi_district(packed: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """If search hits include a unique Delhi district, prefer it over MCs/etc."""
    steward = _steward_match(packed)
    if not steward:
        return None
    kind = packed.get("kind")
    candidates = steward.get("candidates") or []
    delhi_districts = [
        c for c in candidates
        if c.get("entity_type") == "district" and _under_delhi(c)
    ]
    if len(delhi_districts) == 1:
        return _steward_from_candidate(delhi_districts[0], kind=kind)
    if (
        steward.get("entity_type") == "district"
        and _under_delhi(steward)
        and not steward.get("ambiguous")
    ):
        return steward
    return None


def _steward_from_state_abbrev(record: Dict[str, Any]) -> Dict[str, Any]:
    """Unique state/UT abbrev hit — same autofill shape as exact name."""
    candidate = _candidate_from_hit(record)
    return _steward_from_candidate(candidate, kind="state abbrev")


# Totals and country rows in place-name columns: never a place to code.
_AGGREGATE_LABELS = frozenset(
    {
        "india", "allindia", "total", "grandtotal", "all", "allstates", "allstatesuts",
        "allstatesandunionterritories", "alldistricts", "overall", "statetotal",
        "districttotal", "subtotal",
    }
)


def is_aggregate_label(value: Any) -> bool:
    from app.services.classification.lgd_directory import compact_name

    return compact_name(str(value or "")) in _AGGREGATE_LABELS


def match_lgd_values(
    values: List[Any], states: Optional[frozenset] = None
) -> Dict[str, Dict[str, Any]]:
    """Return ``{ input_value: steward_match }`` using explorer search per value.

    Short Delhi area labels (East, West, North East, …) first try the raw
    token so district ``North`` wins over ``North Delhi Municipal Corporation``
    (which ``North Delhi`` expansion would hit). Expanded ``{name} Delhi``
    remains the fallback when no Delhi district matches the raw label.
    Results are still keyed by the original input.

    State/UT abbreviations autofill only when the full value batch passes the
    shared abbrev-column gate (API is otherwise ungated).

    ``states`` (LGD state codes) limits matches to entities in those states;
    State/UT nodes always stay in. Aggregate labels ("India", "Total") are
    never matched.
    """
    from app.services.classification.lgd_aliases import ENABLE_STATE_ABBREV_ALIASES
    from app.services.classification.lgd_column_probe import state_abbrev_column_ok
    from app.services.classification.lgd_directory import strip_list_number

    directory = get_lgd_directory()
    value_list = list(values or [])
    abbrev_ok = bool(
        ENABLE_STATE_ABBREV_ALIASES and state_abbrev_column_ok(value_list)
    )
    out: Dict[str, Dict[str, Any]] = {}
    seen: set[str] = set()
    for raw in value_list:
        value = str(raw).strip() if raw is not None else ""
        if not value or value in seen:
            continue
        seen.add(value)
        if is_aggregate_label(value):
            continue
        steward = _match_one(directory, value, states, abbrev_ok)
        if not _fills(steward):
            # "10. Jammu & Kashmir": the list number defeats the search. Match the
            # bare name with the same rules and use it when it does better than
            # the label as written; a label that already fills a code is kept.
            bare = strip_list_number(value)
            if bare and not is_aggregate_label(bare):
                bare_match = _match_one(directory, bare, states, abbrev_ok)
                if _better(bare_match, steward):
                    bare_match["matched_as"] = bare
                    steward = bare_match
        if steward:
            out[value] = steward
    return out


# Search kinds from clearest to loosest (Directory.search's cascade order).
_KIND_RANK = {
    kind: i for i, kind in enumerate(
        ("code", "state abbrev", "exact name", "normalized name",
         "partial name", "fuzzy name", "similar name")
    )
}


def _fills(match: Optional[Dict[str, Any]]) -> bool:
    return bool(match and match.get("auto_fill") and not match.get("ambiguous"))


def _better(candidate: Optional[Dict[str, Any]], current: Optional[Dict[str, Any]]) -> bool:
    """True when candidate is a better match than current (which does not fill)."""
    if not candidate:
        return False
    if current is None or _fills(candidate):
        return True
    worst = len(_KIND_RANK)
    return _KIND_RANK.get(candidate.get("kind"), worst) < _KIND_RANK.get(current.get("kind"), worst)


def _match_one(
    directory: Directory,
    value: str,
    states: Optional[frozenset],
    abbrev_ok: bool,
) -> Optional[Dict[str, Any]]:
    """One value through the abbrev → Delhi area → search cascade (or None)."""
    from app.services.classification.title_places import (
        expand_delhi_area_query,
        is_delhi_area_short_form,
    )

    if abbrev_ok:
        abbrev_hits = directory.lookup_state_abbrev(value)
        if len(abbrev_hits) == 1 and str(
            abbrev_hits[0].get("entity_type") or ""
        ) == "state":
            return _steward_from_state_abbrev(abbrev_hits[0])

    if is_delhi_area_short_form(value):
        packed_raw = directory.search(value, states=states)
        district = _prefer_delhi_district(packed_raw)
        if district:
            return district

    query = expand_delhi_area_query(value)
    packed = directory.search(query, states=states)
    steward = _steward_match(packed)
    # Fallback: if expanded query missed, try the original token.
    if not steward and query != value:
        packed = directory.search(value, states=states)
        steward = _steward_match(packed)
    if (
        steward
        and states is None
        and steward.get("kind") == "partial name"
        and steward.get("entity_type") in _WEAK_VOTE_TYPES
        and steward.get("auto_fill")
    ):
        # Across every state a partial hit on a village or ward name
        # is too loose to fill ("Chennai" -> village "Chennaithodi").
        steward.update(
            auto_fill=False,
            needs_manual_review=True,
            confidence="medium",
            review_reason="partial match on a village/ward name across all states",
        )
    return steward


# ---------------------------------------------------------------------------
# Matching one column (or one set of title places) within chosen states
# ---------------------------------------------------------------------------

# Kinds that say clearly where a value is (used to detect a column's states
# and its entity type). Partial and fuzzy matches are too loose to vote.
_CLEAR_KINDS = frozenset({"code", "exact name", "normalized name"})
# Village and ward names repeat across states far more than district or
# town names, so a hit on only those counts half towards a state.
_WEAK_VOTE_TYPES = frozenset({"village", "ward"})
_AUTO_MIN_VOTES = 3
_AUTO_SHARE = 0.8
_AUTO_MAX_STATES = 3
_TYPE_MIN_HITS = 3
_TYPE_SHARE = 0.6
_CANDIDATE_CAP = 30  # Directory.search's default limit


def detailed_states(directory: Optional[Directory] = None) -> List[Dict[str, Any]]:
    """States/UTs with codes below state level loaded: ``[{code, name, entities}]``."""
    directory = directory or get_lgd_directory()
    cached = getattr(directory, "_detailed_states", None)
    if cached is not None:
        return cached
    counts: Dict[str, int] = {}
    for record in directory.entities:
        code = record.get("state_code")
        if code and record.get("entity_type") != "state":
            counts[code] = counts.get(code, 0) + 1
    names = {
        str(r.get("lgd_code")): r.get("name_english")
        for r in directory.entities if r.get("entity_type") == "state"
    }
    out = [
        {"code": code, "name": names.get(code) or code, "entities": n}
        for code, n in sorted(counts.items(), key=lambda kv: int(kv[0]))
    ]
    directory._detailed_states = out  # type: ignore[attr-defined]
    return out


def _state_vote(match: Dict[str, Any]) -> Optional[tuple]:
    """(state_code, weight) when a value clearly sits in exactly one state."""
    if match.get("kind") not in _CLEAR_KINDS:
        return None
    candidates = [
        c for c in (match.get("candidates") or []) if c.get("entity_type") != "state"
    ]
    if not candidates or len(match.get("candidates") or []) >= _CANDIDATE_CAP:
        return None
    # A district, sub-district or town outweighs same-named villages
    # elsewhere ("Agra" is also a village in West Bengal): when there are
    # such candidates, only they decide the state.
    strong = [c for c in candidates if c.get("entity_type") not in _WEAK_VOTE_TYPES]
    states = {c.get("state_code") for c in (strong or candidates)}
    if len(states) != 1 or None in states:
        return None
    return next(iter(states)), (1.0 if strong else 0.5)


def detect_states(matches: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Which states a column's values are in, from where they clearly match.

    Deterministic counting, no model: each value that matches by code or
    exact/normalized name in exactly one state votes for it. Candidates above
    village/ward level decide that state when there are any (a vote of 1);
    otherwise the village/ward candidates do (a vote of 1/2). With at least 3 votes, one state with 80% of
    the weight, or up to 3 states that together have 80%, become the scope;
    otherwise all states.
    """
    weights: Dict[str, float] = {}
    votes = 0
    by_value: Dict[str, str] = {}
    for value, match in matches.items():
        vote = _state_vote(match)
        if vote is None:
            continue
        code, weight = vote
        weights[code] = weights.get(code, 0.0) + weight
        votes += 1
        by_value[value] = code
    total = sum(weights.values())
    ranked = sorted(weights.items(), key=lambda kv: (-kv[1], int(kv[0])))
    chosen: Optional[List[str]] = None
    if votes >= _AUTO_MIN_VOTES and total:
        covered = 0.0
        picks: List[str] = []
        for code, weight in ranked[:_AUTO_MAX_STATES]:
            picks.append(code)
            covered += weight
            if covered >= _AUTO_SHARE * total:
                chosen = picks
                break
    return {
        "states": chosen,
        "votes": votes,
        "in_scope_votes": sum(1 for m in matches.values()
                              if (v := _state_vote(m)) and chosen and v[0] in chosen),
        "weights": {code: round(w, 2) for code, w in ranked},
        "by_value": by_value,
    }


def _dominant_type(matches: Dict[str, Dict[str, Any]]) -> Optional[str]:
    """The entity type most of a column's clearly matched values can be.

    Counts, per value matched by code or exact/normalized name, each entity
    type among its candidates once. A district column of Karnataka names
    counts "district" for every value even though most are also
    sub-districts and towns. The top type must cover 60% of those values
    (at least 3). A tie settles nothing, except that "district" wins one:
    a district's headquarters sub-district (and often its town) carries the
    district's name, so a district column always ties with those.
    """
    counts: Dict[str, int] = {}
    clear = 0
    for match in matches.values():
        if match.get("kind") not in _CLEAR_KINDS:
            continue
        types = {
            str(c.get("entity_type") or "") for c in (match.get("candidates") or [])
        } or {str(match.get("entity_type") or "")}
        types.discard("")
        if not types:
            continue
        clear += 1
        for etype in types:
            counts[etype] = counts.get(etype, 0) + 1
    if not counts:
        return None
    n = max(counts.values())
    top = sorted(etype for etype, count in counts.items() if count == n)
    if len(top) > 1:
        if "district" not in top:
            return None
        top = ["district"]
    if n >= _TYPE_MIN_HITS and n >= _TYPE_SHARE * clear:
        return top[0]
    return None


def _pick(match: Dict[str, Any], candidate: Dict[str, Any], reason: str) -> Dict[str, Any]:
    kind = match.get("kind")
    picked = _steward_from_candidate(candidate, kind=kind)
    if candidate.get("entity_type") == "state" and kind in _REVIEW_KINDS:
        # Same rule as a unique state fuzzy hit: only 36 states to confuse.
        picked.update(auto_fill=True, needs_manual_review=False, confidence="high")
    picked["resolved_by"] = reason
    picked["alternates"] = [c for c in match.get("candidates") or [] if c is not candidate][:5]
    return picked


def resolve_ties(matches: Dict[str, Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    """Settle ambiguous values using the rest of the column.

    1. Column type: when most clear matches in the column are one entity type
       (60%, at least 3), an ambiguous value with exactly one candidate of
       that type takes it ("Lucknow" in a district column).
    2. State first: an ambiguous value with exactly one State/UT candidate
       takes it ("Bihar", code "7").
    """
    dominant = _dominant_type(matches)
    out: Dict[str, Dict[str, Any]] = {}
    for value, match in matches.items():
        if not match.get("ambiguous"):
            out[value] = match
            continue
        candidates = match.get("candidates") or []
        typed = [c for c in candidates if dominant and c.get("entity_type") == dominant]
        states = [c for c in candidates if c.get("entity_type") == "state"]
        if len(typed) == 1:
            out[value] = _pick(match, typed[0], f"column type: {dominant}")
        elif len(states) == 1:
            out[value] = _pick(match, states[0], "state first")
        else:
            out[value] = match
    return out


def normalize_scope(scope: Any) -> Dict[str, Any]:
    """``{"mode": "auto"|"all"|"states", "states": [codes]}`` from request input."""
    if not isinstance(scope, dict):
        scope = {"mode": str(scope or "auto")}
    mode = str(scope.get("mode") or "auto").strip().lower()
    states = [str(c).strip().lstrip("0") or "0" for c in (scope.get("states") or []) if str(c).strip()]
    if mode not in {"auto", "all", "states"}:
        mode = "auto"
    if mode == "states" and not states:
        mode = "auto"
    return {"mode": mode, "states": sorted(set(states), key=int) if mode == "states" else []}


def _state_names(codes: Optional[List[str]], directory: Directory) -> List[str]:
    names = {
        str(r.get("lgd_code")): r.get("name_english")
        for r in directory.entities if r.get("entity_type") == "state"
    }
    return [names.get(c) or c for c in codes or []]


def match_lgd_column(values: List[Any], scope: Any = None) -> Dict[str, Any]:
    """Match one column's values within a scope of states.

    ``scope`` is ``{"mode": "auto"}`` (default: detect the states from the
    values), ``{"mode": "all"}``, or ``{"mode": "states", "states": [codes]}``.
    Returns ``{"matches", "scope", "available_states"}``; ``scope`` says
    which states were used and, for auto, why.
    """
    directory = get_lgd_directory()
    wanted = normalize_scope(scope)
    detection = None
    if wanted["mode"] == "states":
        codes: Optional[List[str]] = wanted["states"]
    elif wanted["mode"] == "all":
        codes = None
    else:
        unscoped = match_lgd_values(values)
        detection = detect_states(unscoped)
        codes = detection["states"]
    matches = match_lgd_values(values, states=frozenset(codes) if codes else None)
    outside: List[str] = []
    if detection is not None and codes:
        # A value that clearly sits in a state outside the detected scope
        # keeps its own match rather than being forced into the scope
        # ("Allahabad" in a mostly Haryana column is not a Haryana village).
        for value, state in detection["by_value"].items():
            if state not in codes and value in unscoped:
                matches[value] = unscoped[value]
                outside.append(value)
    matches = resolve_ties(matches)
    names = _state_names(codes, directory)
    if codes:
        label = ", ".join(names)
        if detection is not None:
            summary = f"Auto: {label} ({detection['in_scope_votes']} of {detection['votes']} clear matches)"
        else:
            summary = label
    elif detection is not None:
        summary = (
            f"Auto: all states (only {detection['votes']} clear match(es))"
            if detection["votes"] < _AUTO_MIN_VOTES
            else "Auto: all states (no 1-3 states hold most clear matches)"
        )
    else:
        summary = "All states"
    resolved = {
        "mode": wanted["mode"],
        "states": codes,
        "state_names": names,
        "summary": summary,
    }
    if detection is not None:
        resolved["detected"] = {
            "votes": detection["votes"],
            "weights": detection["weights"],
        }
        if outside:
            resolved["matched_outside"] = outside
            resolved["summary"] += f"; {len(outside)} value(s) matched in their own state"
    return {
        "matches": matches,
        "scope": resolved,
        "available_states": detailed_states(directory),
    }
