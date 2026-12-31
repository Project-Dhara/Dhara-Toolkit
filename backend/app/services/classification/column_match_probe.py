"""Values-based Classify match probe: stratified sample + domain + verify-all merge.

Domain embeddings prioritize; keyword/fuzzy verification always runs when
``DHARA_CLASSIFY_DOMAIN_VERIFY_ALL`` is on (default). Thresholds apply per path
before whole-path pick. Never mixes path stats. Never flips Settings selection.
"""
from __future__ import annotations

import csv
import hashlib
import json
import os
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from app.services.classification import probe_knobs
from app.services.classification.domain_prototypes import (
    domain_config_version,
    domain_stage_fingerprint,
    score_domains,
)
from app.services.classification.residual_profiles import (
    is_aggregate_label,
    is_residual_input_label,
    title_is_residual,
)
from app.services.classification.standard_config import (
    ResidualProfile,
    StandardHierarchyConfig,
    all_bundled_configs,
    get_config,
)

_DATA_DIR = Path(__file__).resolve().parents[3] / "data"
_CACHE_DIR = _DATA_DIR / "classify_probe_cache"
# version → (rows, titles, exact, inverted, row_tokens, levels)
_TITLE_CACHE: Dict[str, Tuple[str, tuple]] = {}
_TITLE_LOCK = threading.Lock()
_RESULT_CACHE: Dict[str, Dict[str, Any]] = {}
_RESULT_LOCK = threading.Lock()

# Invalidate disk/memory probe caches when probe behaviour changes.
_PROBE_SCHEMA = "probe_v5_nic_native_headers"

# Concordance CSV columns → canonical hierarchy level per standard family.
_NCO_LEVEL_COLUMNS: Tuple[Tuple[str, str, str], ...] = (
    ("division", "Division_Code", "Division_Title"),
    ("subdivision", "SubDivision_Code", "SubDivision_Title"),
    ("group", "Group_Code", "Group_Title"),
    ("family", "Family_Code", "Family_Title"),
    ("occupation", "NCO_2015_Code", "Occupation_Title"),
)
# Bundled nic_*_concordance.csv uses native NIC headers (not NCO storage aliases).
_NIC_LEVEL_COLUMNS: Tuple[Tuple[str, str, str], ...] = (
    ("section", "Section_Code", "Section_Title"),
    ("division", "Division_Code", "Division_Title"),
    ("group", "Group_Code", "Group_Title"),
    ("class", "Class_Code", "Class_Title"),
    ("subclass", "Sub_Class_Code", "Sub_Class_Title"),
)
# Older NIC extracts remapped into NCO-shaped slots — used only when Section_Code
# is absent so native files keep precedence.
_NIC_LEVEL_COLUMNS_LEGACY: Tuple[Tuple[str, str, str], ...] = (
    ("section", "Division_Code", "Division_Title"),
    ("division", "SubDivision_Code", "SubDivision_Title"),
    ("group", "Group_Code", "Group_Title"),
    ("class", "Family_Code", "Family_Title"),
    ("subclass", "NIC_LEAF", "Occupation_Title"),  # NIC_LEAF resolved per standard
)


@dataclass
class PathStats:
    hits: int = 0
    attempted: int = 0
    hit_rate: float = 0.0
    path: str = ""  # "domain" | "verify"

    def refresh_rate(self) -> None:
        self.hit_rate = (self.hits / self.attempted) if self.attempted else 0.0


@dataclass
class StandardProbeResult:
    standard_id: str
    display_name: str
    hits: int
    attempted: int
    hit_rate: float
    qualifies: bool
    path: str
    domain_path: Optional[PathStats] = None
    verify_path: Optional[PathStats] = None


def stratified_sample(values: Sequence[str], sample_size: Optional[int] = None) -> List[str]:
    """Normalize → drop empties → dedupe → stable sort → evenly spaced sample."""
    size = sample_size if sample_size is not None else probe_knobs.probe_sample_size()
    seen = set()
    uniq: List[str] = []
    for raw in values or []:
        s = str(raw or "").strip()
        if not s:
            continue
        key = s.lower()
        if key in seen:
            continue
        seen.add(key)
        uniq.append(s)
    uniq.sort(key=lambda x: x.lower())
    n = len(uniq)
    if n <= size:
        return list(uniq)
    # Evenly spaced indices across sorted list (not first N lex values).
    if size == 1:
        return [uniq[n // 2]]
    out = []
    for i in range(size):
        idx = int(round(i * (n - 1) / (size - 1)))
        out.append(uniq[idx])
    # Dedupe while preserving order (rounding can collide on tiny n/size gaps).
    seen_idx = set()
    final = []
    for v in out:
        k = v.lower()
        if k in seen_idx:
            continue
        seen_idx.add(k)
        final.append(v)
    return final


def sample_content_hash(sample: Sequence[str]) -> str:
    payload = "\n".join(s.lower() for s in sample)
    return hashlib.sha1(payload.encode("utf-8")).hexdigest()


def path_qualifies(stats: Optional[PathStats], min_hits: int, min_rate: float) -> bool:
    if stats is None or stats.attempted <= 0:
        return False
    stats.refresh_rate()
    return stats.hits >= min_hits and stats.hit_rate >= min_rate


def merge_standard_paths(
    standard_id: str,
    display_name: str,
    domain_path: Optional[PathStats],
    verify_path: Optional[PathStats],
    min_hits: Optional[int] = None,
    min_rate: Optional[float] = None,
) -> StandardProbeResult:
    """Threshold each path independently; keep if either qualifies; both → whole-path pick."""
    hc = min_hits if min_hits is not None else probe_knobs.probe_min_hit_count()
    hr = min_rate if min_rate is not None else probe_knobs.probe_min_hit_rate()
    d_ok = path_qualifies(domain_path, hc, hr)
    v_ok = path_qualifies(verify_path, hc, hr)

    chosen: Optional[PathStats] = None
    if d_ok and v_ok:
        assert domain_path is not None and verify_path is not None
        domain_path.refresh_rate()
        verify_path.refresh_rate()
        # Whole-path by higher hit_rate then hits — never mix maxes across paths.
        if (domain_path.hit_rate, domain_path.hits) >= (verify_path.hit_rate, verify_path.hits):
            chosen = domain_path
        else:
            chosen = verify_path
    elif d_ok:
        chosen = domain_path
    elif v_ok:
        chosen = verify_path

    if chosen is None:
        # Prefer verify stats for display when neither qualifies.
        fallback = verify_path or domain_path or PathStats(path="none")
        fallback.refresh_rate()
        return StandardProbeResult(
            standard_id=standard_id,
            display_name=display_name,
            hits=fallback.hits,
            attempted=fallback.attempted,
            hit_rate=fallback.hit_rate,
            qualifies=False,
            path=fallback.path or "none",
            domain_path=domain_path,
            verify_path=verify_path,
        )

    chosen.refresh_rate()
    return StandardProbeResult(
        standard_id=standard_id,
        display_name=display_name,
        hits=chosen.hits,
        attempted=chosen.attempted,
        hit_rate=chosen.hit_rate,
        qualifies=True,
        path=chosen.path,
        domain_path=domain_path,
        verify_path=verify_path,
    )


def _fuzzy(a: str, b: str) -> float:
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    try:
        if not probe_knobs.rapidfuzz_enabled():
            raise ImportError("rapidfuzz scoring is off for NCO/NIC")
        from rapidfuzz import fuzz
        return float(fuzz.WRatio(a, b)) / 100.0
    except Exception:
        from difflib import SequenceMatcher
        seq = SequenceMatcher(None, a, b).ratio()
        sa = " ".join(sorted(a.split()))
        sb = " ".join(sorted(b.split()))
        return max(seq, SequenceMatcher(None, sa, sb).ratio())


def _norm_title(text: str) -> str:
    return " ".join(str(text or "").lower().split())


def _concordance_path(config: StandardHierarchyConfig) -> Optional[Path]:
    name = config.concordance_filename
    if not name:
        return None
    path = _DATA_DIR / name
    return path if path.is_file() else None


def _content_hash_for_config(config: StandardHierarchyConfig) -> str:
    path = _concordance_path(config)
    if not path:
        return f"{config.id}:missing"
    st = path.stat()
    raw = f"{config.id}|{path.name}|{st.st_size}|{int(st.st_mtime)}"
    return hashlib.sha1(raw.encode("utf-8")).hexdigest()[:16]


_LEAF_CODE_COLUMNS = (
    "Sub_Class_Code",
    "NCO_2015_Code",
    "NIC_2008_Code",
    "NIC_2025_Code",
    "Code",
)
_LEAF_TITLE_COLUMNS = (
    "Sub_Class_Title",
    "Occupation_Title",
    "Industry_Title",
    "Title",
)
_CODE_COL_BY_STANDARD = {
    "nco_2015": "NCO_2015_Code",
    "nic_2008": "NIC_2008_Code",
    "nic_2025": "NIC_2025_Code",
}


def _empty_index() -> tuple:
    # rows: List[Tuple[level, code, title]]
    return ([], [], {}, {}, [], [])


def _resolve_nic_level_columns(
    fields: set,
) -> Tuple[Tuple[str, str, str], ...]:
    """Pick native NIC headers when present; else legacy NCO-shaped aliases."""
    if "Section_Code" in fields and "Sub_Class_Code" in fields:
        return _NIC_LEVEL_COLUMNS
    leaf_code_preferred = None
    for cand in ("Sub_Class_Code", "NIC_2008_Code", "NIC_2025_Code"):
        if cand in fields:
            leaf_code_preferred = cand
            break
    out: List[Tuple[str, str, str]] = []
    for level, code_h, title_h in _NIC_LEVEL_COLUMNS_LEGACY:
        if code_h == "NIC_LEAF":
            code_h = leaf_code_preferred or "NIC_2025_Code"
            if title_h == "Occupation_Title" and "Sub_Class_Title" in fields:
                title_h = "Sub_Class_Title"
            elif title_h not in fields and "Industry_Title" in fields:
                title_h = "Industry_Title"
        out.append((level, code_h, title_h))
    return tuple(out)


def _level_column_specs(
    config: StandardHierarchyConfig,
    fields: Optional[set] = None,
) -> Tuple[Tuple[str, str, str], ...]:
    """Return (canonical_level, code_header, title_header) specs for this standard."""
    if config.id.startswith("nic_"):
        return _resolve_nic_level_columns(fields or set())
    return _NCO_LEVEL_COLUMNS


def _cached_hierarchy_index(config: StandardHierarchyConfig) -> tuple:
    """Return (rows, titles, exact, inverted, row_tokens, levels) for all hierarchy levels.

    ``rows`` entries are ``(level, code, title)`` with canonical level names.
    """
    path = _concordance_path(config)
    if not path:
        return _empty_index()
    version = f"{_PROBE_SCHEMA}:{_content_hash_for_config(config)}"
    with _TITLE_LOCK:
        cached = _TITLE_CACHE.get(config.id)
        if cached and cached[0] == version:
            return cached[1]

    rows: List[Tuple[str, str, str]] = []
    seen: set = set()
    with path.open("r", encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = {(f or "").strip() for f in (reader.fieldnames or [])}
        specs = [
            (level, code_h, title_h)
            for level, code_h, title_h in _level_column_specs(config, fields)
            if code_h in fields and title_h in fields
        ]
        # Fallback: leaf-only if hierarchy columns missing.
        if not specs:
            preferred = _CODE_COL_BY_STANDARD.get(config.id)
            code_header = preferred if preferred in fields else next(
                (c for c in _LEAF_CODE_COLUMNS if c in fields), None
            )
            title_header = next((c for c in _LEAF_TITLE_COLUMNS if c in fields), None)
            if code_header and title_header:
                specs = [(config.leaf_level, code_header, title_header)]
        if not specs:
            packed = _empty_index()
            with _TITLE_LOCK:
                _TITLE_CACHE[config.id] = (version, packed)
            return packed
        for rec in reader:
            for level, code_h, title_h in specs:
                code = str(rec.get(code_h) or "").strip()
                title = str(rec.get(title_h) or "").strip()
                if not code or not title:
                    continue
                # Accept only codes valid for this canonical level.
                if not config.validate_code(level, code):
                    fmt = config.format_for(level)
                    if fmt is None or not fmt.matches(code):
                        # Digit padding when concordance omitted leading zeros.
                        if code.isdigit() and fmt is not None and fmt.digit_width:
                            padded = code.zfill(fmt.digit_width)
                            if config.validate_code(level, padded) or fmt.matches(padded):
                                code = padded
                            else:
                                continue
                        else:
                            continue
                key = (level, code, _norm_title(title))
                if key in seen:
                    continue
                seen.add(key)
                rows.append((level, code, title))

    titles, exact, inverted, row_tokens = _build_title_index(rows)
    levels = [r[0] for r in rows]
    packed = (rows, titles, exact, inverted, row_tokens, levels)
    with _TITLE_LOCK:
        _TITLE_CACHE[config.id] = (version, packed)
    return packed


def _cached_leaf_index(config: StandardHierarchyConfig) -> tuple:
    """Compat wrapper returning leaf-only ``(code, title)`` rows for older callers."""
    rows, _titles, _exact, _inverted, _row_tokens, _levels = _cached_hierarchy_index(config)
    leaf_rows = [(c, t) for (lvl, c, t) in rows if lvl == config.leaf_level]
    if not leaf_rows:
        leaf_rows = [(c, t) for (_lvl, c, t) in rows]
    titles2, exact2, inverted2, row_tokens2 = _build_title_index(
        [(c, t) for (c, t) in leaf_rows]
    )
    return (leaf_rows, titles2, exact2, inverted2, row_tokens2)


def _residual_profile(config: StandardHierarchyConfig) -> ResidualProfile:
    from app.services.classification.residual_profiles import get_residual_profile
    return get_residual_profile(config)


def _is_valid_hit(
    label: str,
    code: str,
    title: str,
    config: StandardHierarchyConfig,
    level: Optional[str] = None,
) -> bool:
    """Valid hit: code matches the given hierarchy level; not residual / aggregate."""
    profile = _residual_profile(config)
    if is_aggregate_label(label, profile):
        return False
    if is_residual_input_label(label, profile) and profile.not_classifiable_on_residual_input:
        return False
    if title_is_residual(title, profile):
        return False
    check_level = level or config.leaf_level
    if not config.validate_code(check_level, code):
        fmt = config.format_for(check_level)
        if fmt is None or not fmt.matches(code):
            return False
    return True


def _token_set(text: str) -> set[str]:
    return {t for t in str(text or "").lower().split() if t}


def _build_title_index(
    rows: Sequence[Tuple],
) -> Tuple[List[str], Dict[str, int], Dict[str, List[int]], List[set]]:
    """Normalized titles, exact map, token→row inverted index, per-row tokens.

    ``rows`` may be ``(code, title)`` or ``(level, code, title)``.
    """
    titles: List[str] = []
    exact: Dict[str, int] = {}
    inverted: Dict[str, List[int]] = {}
    row_tokens: List[set] = []
    for i, row in enumerate(rows):
        title = row[-1]
        tnorm = _norm_title(title)
        titles.append(tnorm)
        toks = _token_set(tnorm)
        row_tokens.append(toks)
        if tnorm and tnorm not in exact:
            exact[tnorm] = i
        for tok in toks:
            inverted.setdefault(tok, []).append(i)
    return titles, exact, inverted, row_tokens


def _candidate_indices(
    norm: str,
    inverted: Dict[str, List[int]],
    row_count: int,
    limit: int = 80,
) -> List[int]:
    toks = _token_set(norm)
    if not toks:
        return []
    scores: Dict[int, int] = {}
    # Prefer rarer tokens first.
    ordered = sorted(toks, key=lambda t: len(inverted.get(t) or []), reverse=False)
    for tok in ordered[:8]:
        for idx in inverted.get(tok) or []:
            scores[idx] = scores.get(idx, 0) + 1
    if not scores:
        return []
    ranked = sorted(scores.items(), key=lambda kv: (-kv[1], kv[0]))
    return [i for i, _ in ranked[:limit]]


def _best_keyword_match(
    label: str,
    rows: Sequence[Tuple[str, str, str]],
    titles: Sequence[str],
    exact: Dict[str, int],
    inverted: Dict[str, List[int]],
    row_tokens: Sequence[set],
    config: StandardHierarchyConfig,
    threshold: float,
) -> Optional[Tuple[str, str, str, float]]:
    """Keyword / fuzzy only — returns (level, code, title, score) or None."""
    norm = _norm_title(label)
    if not norm or not rows:
        return None
    # Exact title hit.
    idx = exact.get(norm)
    if idx is not None:
        level, code, title = rows[idx]
        if _is_valid_hit(label, code, title, config, level=level):
            return level, code, title, 1.0

    q_toks = _token_set(norm)
    candidates = _candidate_indices(norm, inverted, len(rows))
    if not candidates:
        return None

    # rapidfuzz over the candidate subset, when turned on (probe_knobs).
    try:
        if not probe_knobs.rapidfuzz_enabled():
            raise ImportError("rapidfuzz scoring is off for NCO/NIC")
        from rapidfuzz import fuzz, process
        subset = [titles[i] for i in candidates]
        found = process.extractOne(
            norm,
            subset,
            scorer=fuzz.WRatio,
            score_cutoff=int(threshold * 100),
        )
        if found:
            _tnorm, score, local_idx = found[0], float(found[1]) / 100.0, int(found[2])
            hit_idx = candidates[local_idx]
            level, code, title = rows[hit_idx]
            if _is_valid_hit(label, code, title, config, level=level):
                return level, code, title, score
        return None
    except Exception:
        pass

    best: Optional[Tuple[str, str, str, float]] = None
    for hit_idx in candidates:
        tnorm = titles[hit_idx]
        d_toks = row_tokens[hit_idx]
        if not d_toks:
            continue
        inter = len(q_toks & d_toks)
        if not inter:
            continue
        precision = inter / max(len(d_toks), 1)
        recall = inter / max(len(q_toks), 1)
        f1 = 2 * precision * recall / max(precision + recall, 1e-9)
        score = f1
        if f1 >= 0.55 and len(norm) <= 64 and len(tnorm) <= 96:
            score = max(score, _fuzzy(norm, tnorm))
        if score < threshold:
            continue
        level, code, title = rows[hit_idx]
        if not _is_valid_hit(label, code, title, config, level=level):
            continue
        if best is None or score > best[3]:
            best = (level, code, title, score)
    return best


def _nco_crosswalk_probe_outcome(label: str) -> Optional[str]:
    """NCO seed crosswalk outcome for probe: ``hit``, ``skip``, or None (miss).

    - exact / span / ambiguous → ``hit`` (matchable; span is not treated as leaf exact)
    - not_an_occupation → ``skip`` (exclude from attempted)
    - no rows → None (fall through to keyword)
    """
    try:
        from app.services.classification.nco_matching import (
            load_legacy_crosswalk,
            normalize_occupation_value,
        )
        from app.services.classification.nco_pipeline import expand_abbreviations, normalize_text
    except Exception:
        return None
    crosswalk = load_legacy_crosswalk()
    if not crosswalk:
        return None
    raw_norm = normalize_occupation_value(label)
    rows = crosswalk.get(raw_norm) or []
    if not rows:
        expanded = expand_abbreviations(normalize_text(label))
        rows = crosswalk.get(normalize_occupation_value(expanded)) or []
    if not rows:
        return None
    mapping_type = (rows[0].get("mapping_type") or "").lower()
    target_level = (rows[0].get("target_level") or "").lower()
    if mapping_type == "not_an_occupation" or target_level == "not_an_occupation":
        return "skip"
    # exact, span, or multi-candidate → matchable (Suggest treats span as reviewable).
    return "hit"


def probe_standard_keyword(
    sample: Sequence[str],
    config: StandardHierarchyConfig,
    path_name: str = "verify",
) -> PathStats:
    rows, titles, exact, inverted, row_tokens, _levels = _cached_hierarchy_index(config)
    threshold = probe_knobs.probe_fuzzy_threshold()
    stats = PathStats(path=path_name)
    profile = _residual_profile(config)
    use_crosswalk = config.id == "nco_2015"
    for label in sample:
        if is_aggregate_label(label, profile):
            continue
        if is_residual_input_label(label, profile) and profile.not_classifiable_on_residual_input:
            continue
        if use_crosswalk:
            cw = _nco_crosswalk_probe_outcome(label)
            if cw == "skip":
                continue
            if cw == "hit":
                stats.attempted += 1
                stats.hits += 1
                continue
        stats.attempted += 1
        hit = _best_keyword_match(
            label, rows, titles, exact, inverted, row_tokens, config, threshold,
        )
        if hit is not None:
            stats.hits += 1
    stats.refresh_rate()
    return stats


def _configured_standards() -> List[StandardHierarchyConfig]:
    """Bundled standards with concordance on disk (isolated; Settings is_selected unused)."""
    out = []
    for cfg in all_bundled_configs():
        if _concordance_path(cfg):
            out.append(cfg)
    return out


def _cache_key(sample: Sequence[str], standard_ids: Sequence[str]) -> str:
    parts = [
        _PROBE_SCHEMA,
        sample_content_hash(sample),
        probe_knobs.knobs_fingerprint(),
        domain_stage_fingerprint(),
        domain_config_version(),
        ",".join(sorted(standard_ids)),
    ]
    for sid in sorted(standard_ids):
        cfg = get_config(sid)
        if cfg:
            parts.append(_content_hash_for_config(cfg))
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()


def _read_disk_cache(key: str) -> Optional[Dict[str, Any]]:
    if not probe_knobs.probe_cache_enabled():
        return None
    path = _CACHE_DIR / f"{key}.json"
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None


def _write_disk_cache(key: str, payload: Dict[str, Any]) -> None:
    if not probe_knobs.probe_cache_enabled():
        return
    try:
        _CACHE_DIR.mkdir(parents=True, exist_ok=True)
        path = _CACHE_DIR / f"{key}.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
    except Exception:
        pass


def probe_column_values(values: Sequence[str]) -> Dict[str, Any]:
    """Run domain (optional) + verify-all keyword merge for a column's values.

    Returns dict with suggest_candidates, matchable, domain_key, domain_confidence,
    selected_standard_id (auto when exactly one qualifier), sample_hash.
    """
    sample = stratified_sample(values)
    configs = _configured_standards()
    if not sample or not configs:
        return {
            "matchable": False,
            "suggest_candidates": [],
            "domain_key": None,
            "domain_confidence": "inconclusive",
            "selected_standard_id": None,
            "sample_hash": sample_content_hash(sample) if sample else "",
            "auto_selected": False,
        }

    std_ids = [c.id for c in configs]
    key = _cache_key(sample, std_ids)
    with _RESULT_LOCK:
        mem = _RESULT_CACHE.get(key)
    if mem:
        return mem
    disk = _read_disk_cache(key)
    if disk:
        with _RESULT_LOCK:
            _RESULT_CACHE[key] = disk
        return disk

    domain = score_domains(sample)
    domain_stats: Dict[str, PathStats] = {}
    verify_stats: Dict[str, PathStats] = {}

    # 1) Optional strong-domain catalogue probe (keyword/fuzzy; no embed index rebuild).
    if domain.confidence == "strong" and domain.candidate_standard_ids:
        for sid in domain.candidate_standard_ids:
            cfg = get_config(sid)
            if cfg is None or cfg.id not in {c.id for c in configs}:
                continue
            domain_stats[cfg.id] = probe_standard_keyword(sample, cfg, path_name="domain")

    # 2) Mandatory lightweight verification of all standards (default on),
    #    or weak/inconclusive → verify-all via domain fallback.
    run_verify = (
        probe_knobs.domain_verify_all_enabled()
        or domain.confidence != "strong"
        or probe_knobs.domain_fallback_enabled()
    )
    if domain.confidence != "strong":
        run_verify = True  # weak / inconclusive: verify-all only path
    if run_verify:
        for cfg in configs:
            verify_stats[cfg.id] = probe_standard_keyword(sample, cfg, path_name="verify")

    merged: List[StandardProbeResult] = []
    for cfg in configs:
        result = merge_standard_paths(
            standard_id=cfg.id,
            display_name=cfg.display_name,
            domain_path=domain_stats.get(cfg.id),
            verify_path=verify_stats.get(cfg.id),
        )
        merged.append(result)

    qualifiers = [r for r in merged if r.qualifies]
    qualifiers.sort(key=lambda r: (-r.hit_rate, -r.hits, r.display_name))

    candidates = [
        {
            "standard_id": r.standard_id,
            "name": r.display_name,
            "hits": r.hits,
            "attempted": r.attempted,
            "hit_rate": round(r.hit_rate, 4),
            "path": r.path,
        }
        for r in qualifiers
    ]

    auto_id = candidates[0]["standard_id"] if len(candidates) == 1 else None
    payload = {
        "matchable": bool(candidates),
        "suggest_candidates": candidates,
        "domain_key": domain.domain_key,
        "domain_confidence": domain.confidence,
        "domain_scores": domain.scores,
        "selected_standard_id": auto_id,
        "auto_selected": auto_id is not None,
        "sample_hash": sample_content_hash(sample),
        "probed_at": time.time(),
        "all_results": [
            {
                "standard_id": r.standard_id,
                "name": r.display_name,
                "qualifies": r.qualifies,
                "hits": r.hits,
                "attempted": r.attempted,
                "hit_rate": round(r.hit_rate, 4),
                "path": r.path,
            }
            for r in merged
        ],
    }
    with _RESULT_LOCK:
        _RESULT_CACHE[key] = payload
    _write_disk_cache(key, payload)
    return payload


def clear_probe_caches() -> None:
    with _RESULT_LOCK:
        _RESULT_CACHE.clear()
    with _TITLE_LOCK:
        _TITLE_CACHE.clear()


def _partial_probe_fields(probe: Dict[str, Any]) -> Dict[str, Any]:
    """Best per-standard hits and non-qualifying standards with ≥1 hit.

    Display-only signals: they never change ``matchable`` / ``suggest_candidates``
    or the auto-select thresholds.
    """
    results = [r for r in (probe.get("all_results") or []) if isinstance(r, dict)]
    best_hits = 0
    best_rate = 0.0
    for r in results:
        hits = int(r.get("hits") or 0)
        rate = float(r.get("hit_rate") or 0.0)
        if (hits, rate) > (best_hits, best_rate):
            best_hits, best_rate = hits, rate
    qualified = {
        c.get("standard_id") for c in (probe.get("suggest_candidates") or []) if isinstance(c, dict)
    }
    partial = [
        {
            "standard_id": r.get("standard_id"),
            "name": r.get("name"),
            "hits": int(r.get("hits") or 0),
            "attempted": int(r.get("attempted") or 0),
            "hit_rate": float(r.get("hit_rate") or 0.0),
            "path": r.get("path"),
        }
        for r in results
        if not r.get("qualifies")
        and r.get("standard_id") not in qualified
        and int(r.get("hits") or 0) >= 1
    ]
    partial.sort(key=lambda c: (-c["hit_rate"], -c["hits"], str(c.get("name") or "")))
    return {
        "best_hits": best_hits,
        "best_hit_rate": round(best_rate, 4),
        "partial_candidates": partial,
    }


def probe_result_to_suggest_meta(probe: Dict[str, Any]) -> Dict[str, Any]:
    """Slim fields attached to Classify column payloads."""
    return {
        "matchable": bool(probe.get("matchable")),
        "suggest_candidates": list(probe.get("suggest_candidates") or []),
        "domain_key": probe.get("domain_key"),
        "domain_confidence": probe.get("domain_confidence"),
        "selected_standard_id": probe.get("selected_standard_id"),
        "auto_selected": bool(probe.get("auto_selected")),
        "sample_hash": probe.get("sample_hash") or "",
        **_partial_probe_fields(probe),
    }
