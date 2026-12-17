#!/usr/bin/env python3
"""Evaluate NIC matching against the labelled calibration set.

Runs the *real* matcher (``nco_matching.match_occupation``) over
``positives.csv`` and ``negatives.csv``, then reports:

* positive coverage / code-hit / auto-fill rates, split by subset;
* negative ``auto_fill`` (confident nonsense) and any-code rates;
* a threshold sweep on the emitted fusion score, showing the precision /
  false-suggestion trade-off.

The fusion score is still the max-normalised number the pipeline emits, so the
sweep is only a first-order view. Use ``--dump`` (with ``--raw``) to export the
raw per-signal scores and sweep absolute floors offline.

Usage (from backend/):
    python tests/fixtures/nic_eval/sweep.py
    python tests/fixtures/nic_eval/sweep.py --standard nic_2008
    python tests/fixtures/nic_eval/sweep.py --raw --dump /tmp/nic_eval.csv

No database and no local embedding model are required.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import types
from collections import Counter, defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[2]
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

# The matcher imports psycopg2 for alias persistence, which is irrelevant to
# offline scoring. Stub it when the dependency is absent (CI/desktop-less runs).
try:  # pragma: no cover - environment dependent
    import psycopg2.extras  # noqa: F401
except Exception:  # pragma: no cover
    _pg = types.ModuleType("psycopg2")
    _extras = types.ModuleType("psycopg2.extras")
    _extras.RealDictCursor = object
    _extras.Json = lambda value: value
    _pg.extras = _extras
    sys.modules["psycopg2"] = _pg
    sys.modules["psycopg2.extras"] = _extras

from app.services.classification import nco_matching as matching  # noqa: E402
from app.services.classification.hierarchy_engine import (  # noqa: E402
    HierarchyNode,
    build_registry,
)
from app.services.classification.standard_config import (  # noqa: E402
    NIC_2008,
    NIC_2025,
    get_config,
)

CONFIGS = {"nic_2025": NIC_2025, "nic_2008": NIC_2008}


# --------------------------------------------------------------------------- #
# Standard loading (bundled concordances, no Postgres)
# --------------------------------------------------------------------------- #
def _load_standard(config):
    data_dir = BACKEND / "data"
    concord = data_dir / config.concordance_filename
    nodes_path = data_dir / config.hierarchy_nodes_filename
    if not concord.is_file():
        raise SystemExit(f"missing concordance: {concord}")
    if not nodes_path.is_file():
        raise SystemExit(f"missing hierarchy nodes: {nodes_path}")

    # Use the app's own concordance parser so the offline rows have exactly
    # the shape the database loader stores (NIC headers map into NCO slots).
    from app.services.standards.classification_standards import (
        _row_dicts_from_tuples,
        parse_concordance_csv,
    )

    rows = _row_dicts_from_tuples(parse_concordance_csv(concord.read_bytes()))
    with open(nodes_path, encoding="utf-8") as f:
        raw_nodes = json.load(f)

    nodes = [
        HierarchyNode(
            standard_id=config.id,
            code=str(n["code"]),
            level=str(n["level"]),
            title=str(n.get("title") or ""),
            parent_code=str(n["parent_code"]) if n.get("parent_code") else None,
            parent_level=str(n["parent_level"]) if n.get("parent_level") else None,
        )
        for n in raw_nodes
    ]

    matching.clear_codes_cache()
    matching.set_active_config_key(config.id)
    matching._CODES_CACHE = rows  # noqa: SLF001 - offline injection
    registry = build_registry(nodes, config, standard_id=config.id)
    matching._HIERARCHY_REGISTRY = registry  # noqa: SLF001
    return rows, nodes, registry


# --------------------------------------------------------------------------- #
# Raw-signal capture (monkeypatch _score_pool)
# --------------------------------------------------------------------------- #
class RawRecorder:
    """Capture per-signal scores for every candidate the matcher scores."""

    def __init__(self, pipeline):
        self.pipeline = pipeline
        self.original = pipeline._score_pool
        self.current = {"value": None}
        self.calls = defaultdict(list)
        self.counter = 0

    def install(self):
        recorder = self

        def wrapped(*args, **kwargs):
            scored = recorder.original(*args, **kwargs)
            # _score_pool(level_index, normalized, qset, shortlist, bm25_raw,
            #             max_bm25, semantic_scores, ...)
            shortlist = args[3]
            bm25_raw = args[4]
            max_bm25 = args[5] or 0.0
            phrase_raw = args[9] if len(args) > 9 and isinstance(args[9], dict) else {}
            max_phrase = args[10] if len(args) > 10 else 0.0
            label = "occupation" if recorder.counter == 0 else "hierarchy"
            recorder.counter += 1
            value = recorder.current["value"]
            for (idx, _hits), item in zip(shortlist, scored):
                raw_bm25 = float(bm25_raw.get(idx, 0.0) or 0.0)
                raw_phrase = float(phrase_raw.get(idx, 0.0) or 0.0)
                recorder.calls[value].append({
                    "kind": label,
                    "level": item.get("level"),
                    "code": item.get("code"),
                    "title": item.get("title"),
                    "score": float(item.get("score") or 0.0),
                    "lexical": float(item.get("lexical") or 0.0),
                    "semantic": float(item.get("semantic") or 0.0),
                    "fuzzy": float(item.get("fuzzy") or 0.0),
                    "raw_bm25": raw_bm25,
                    "raw_bm25_norm": (raw_bm25 / max_bm25) if max_bm25 else 0.0,
                    "raw_phrase": raw_phrase,
                    "raw_phrase_norm": (raw_phrase / max_phrase) if max_phrase else 0.0,
                })
            return scored

        self.pipeline._score_pool = wrapped
        return self

    def uninstall(self):
        self.pipeline._score_pool = self.original

    def begin(self, value):
        self.current["value"] = value
        self.counter = 0

    def summary(self, value):
        calls = self.calls.get(value) or []
        out = {}
        for kind in ("occupation", "hierarchy"):
            hit = [c for c in calls if c["kind"] == kind]
            if not hit:
                continue
            best = max(hit, key=lambda c: c["score"])
            out[f"raw_{kind}_score"] = round(best["score"], 4)
            out[f"raw_{kind}_semantic"] = round(best["semantic"], 4)
            out[f"raw_{kind}_fuzzy"] = round(best["fuzzy"], 4)
            out[f"raw_{kind}_bm25"] = round(best["raw_bm25"], 4)
            out[f"raw_{kind}_bm25_norm"] = round(best["raw_bm25_norm"], 4)
            out[f"raw_{kind}_code"] = best["code"]
        out["raw_semantic_max"] = round(
            max((c["semantic"] for c in calls), default=0.0), 4
        )
        out["raw_fuzzy_max"] = round(
            max((c["fuzzy"] for c in calls), default=0.0), 4
        )
        out["raw_bm25_max"] = round(
            max((c["raw_bm25"] for c in calls), default=0.0), 4
        )
        return out


# --------------------------------------------------------------------------- #
# Reading + grading
# --------------------------------------------------------------------------- #
def _read(path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def _alts(row):
    return {c for c in (row.get("acceptable_alternatives") or "").split("|") if c}


def _depth(config, level):
    """0 = section/root, increasing towards leaf. -1 when unknown."""
    try:
        return config.levels.index(level)
    except (ValueError, TypeError):
        return -1


def _is_descendant(registry, code, level, ancestor_code, ancestor_level):
    """True when (level, code) walks up to (ancestor_level, ancestor_code)."""
    if not code or not level or not ancestor_code or not ancestor_level:
        return False
    node = registry.get(level, code)
    seen = set()
    while node is not None:
        key = (node.level, node.code)
        if key in seen:
            return False
        seen.add(key)
        if node.level == ancestor_level and node.code == ancestor_code:
            return True
        if not node.parent_code or not node.parent_level:
            return False
        node = registry.get(node.parent_level, node.parent_code)
    return False


def grade_positive(row, result, config, registry):
    """Grade a positive at the level the input supports.

    The suggestion must be exactly at ``expected_level``. A deeper code is
    ``over_specific`` (false precision) and a shallower code is
    ``under_specific``; both fail even when they sit under the right branch.
    """
    code = (result or {}).get("code")
    rlevel = (result or {}).get("level")
    expected_code = row["expected_code"]
    expected_level = row["expected_level"]
    alts = _alts(row)
    auto = bool((result or {}).get("auto_fill"))
    status = (result or {}).get("status")

    level_hit = bool(code) and rlevel == expected_level and (
        code == expected_code or code in alts
    )
    if level_hit:
        relation = "exact"
    elif not code:
        relation = "none"
    elif _depth(config, rlevel) > _depth(config, expected_level) and _is_descendant(
        registry, code, rlevel, expected_code, expected_level
    ):
        relation = "over_specific"
    elif _depth(config, rlevel) < _depth(config, expected_level) and _is_descendant(
        registry, expected_code, expected_level, code, rlevel
    ):
        relation = "under_specific"
    else:
        relation = "wrong"

    if row.get("outcome_required") == "needs_review":
        passed = not auto
    else:
        passed = level_hit
    return {
        "hit": bool(code) and (code == expected_code or code in alts),
        "level_hit": level_hit,
        "relation": relation,
        "over": relation == "over_specific",
        "under": relation == "under_specific",
        "auto": auto,
        "passed": passed,
        "status": status,
        "code": code,
        "level": rlevel,
        "score": float((result or {}).get("score") or 0.0),
        "any_code": bool(code),
    }


def grade_negative(row, result):
    code = (result or {}).get("code")
    auto = bool((result or {}).get("auto_fill"))
    status = (result or {}).get("status") or ""
    expectation = row.get("expectation")
    if expectation == "unmatched":
        hard = auto
        soft = bool(code)
    elif expectation == "needs_review":
        hard = auto
        soft = False
    elif expectation == "not_an_industry":
        hard = auto
        soft = bool(code) and status not in ("not_an_occupation", "unmatched")
    else:
        hard = auto
        soft = bool(code)
    return {
        "hard_fail": hard,
        "soft_fail": soft,
        "auto": auto,
        "status": status,
        "code": code,
        "level": (result or {}).get("level"),
        "score": float((result or {}).get("score") or 0.0),
        "any_code": bool(code),
    }


def _pct(n, d):
    return f"{100.0 * n / d:5.1f}%" if d else "   n/a"


def _summary(label, rows):
    print(f"\n{label}: {len(rows)} rows")
    if not rows:
        return
    buckets = defaultdict(list)
    for r in rows:
        buckets[r["subset"]].append(r)
    for subset in sorted(buckets):
        sub = buckets[subset]
        print(f"  {subset:<15} n={len(sub):<4}", end="")
        if "level_hit" in sub[0]:
            hits = sum(r["level_hit"] for r in sub)
            over = sum(r["over"] for r in sub)
            under = sum(r["under"] for r in sub)
            autos = sum(r["auto"] for r in sub)
            print(
                f" level_hit={_pct(hits, len(sub))} over={_pct(over, len(sub))} "
                f"under={_pct(under, len(sub))} auto={_pct(autos, len(sub))}"
            )
        else:
            hard = sum(r["hard_fail"] for r in sub)
            anyc = sum(r["any_code"] for r in sub)
            print(
                f" auto_fail={_pct(hard, len(sub))}  any_code={_pct(anyc, len(sub))}"
            )


def _sweep(positives, negatives):
    print("\nScore-floor sweep (suggested = code present and score >= floor)")
    print(" floor | pos_suggested | of which level-correct | coverage | neg_suggested")
    floors = [i / 20 for i in range(21)]
    pos_n = len(positives)
    neg_n = len(negatives)
    for floor in floors:
        p_sug = [r for r in positives if r["any_code"] and r["score"] >= floor]
        p_ok = [r for r in p_sug if r["level_hit"]]
        n_sug = [
            r for r in negatives
            if r["any_code"] and r["score"] >= floor
            and r["status"] not in ("not_an_occupation", "unmatched")
        ]
        precision = _pct(len(p_ok), len(p_sug)) if p_sug else "   n/a"
        print(
            f"  {floor:4.2f} | {len(p_sug):13d} | {precision:>22} | "
            f"{_pct(len(p_ok), pos_n)} | {_pct(len(n_sug), neg_n)}"
        )


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--standard", choices=["nic_2025", "nic_2008", "all"], default="all")
    ap.add_argument("--split", choices=["all", "calibrate", "holdout"], default="all")
    ap.add_argument("--positives", default=str(HERE / "nic_positives.csv"))
    ap.add_argument("--negatives", default=str(HERE / "nic_negatives.csv"))
    ap.add_argument("--dump", default="", help="write per-row results to this CSV")
    ap.add_argument("--raw", action="store_true", help="capture raw per-signal scores")
    ap.add_argument("--limit", type=int, default=0, help="limit rows per file (debug)")
    args = ap.parse_args(argv)

    positives = _read(args.positives)
    negatives = _read(args.negatives)
    if args.split != "all":
        positives = [r for r in positives if r.get("split") == args.split]
        negatives = [r for r in negatives if r.get("split") == args.split]
    if args.limit:
        positives = positives[: args.limit]
        negatives = negatives[: args.limit]

    standards = ["nic_2025", "nic_2008"] if args.standard == "all" else [args.standard]
    all_dump = []

    for sid in standards:
        config = get_config(sid)
        if config is None:
            raise SystemExit(f"unknown standard: {sid}")
        rows, _nodes, registry = _load_standard(config)
        print(f"\n=== {config.display_name} ({sid}) — {len(rows)} leaves ===")

        recorder = None
        if args.raw:
            import app.services.classification.nco_pipeline as pipeline
            recorder = RawRecorder(pipeline).install()

        graded_pos, graded_neg = [], []
        try:
            for bucket, source in (
                ("pos", positives),
                ("neg", negatives),
            ):
                for row in source:
                    if row["standard"] != sid:
                        continue
                    if recorder is not None:
                        recorder.begin(row["value"])
                    result = matching.match_occupation(None, row["value"])
                    if bucket == "pos":
                        graded = grade_positive(row, result, config, registry)
                    else:
                        graded = grade_negative(row, result)
                    graded.update({
                        "value": row["value"],
                        "standard": sid,
                        "subset": row["subset"],
                        "split": row.get("split", ""),
                        "expected": row.get("expected_code") or row.get("expectation"),
                    })
                    if recorder is not None:
                        graded.update(recorder.summary(row["value"]))
                    (graded_pos if bucket == "pos" else graded_neg).append(graded)
        finally:
            if recorder is not None:
                recorder.uninstall()

        _summary("POSITIVES (must match the code AT the expected level)", graded_pos)
        _summary("NEGATIVES (should not auto-fill; generic values should not suggest)",
                 graded_neg)

        if graded_pos:
            total = len(graded_pos)
            hits = sum(r["level_hit"] for r in graded_pos)
            over = sum(r["over"] for r in graded_pos)
            under = sum(r["under"] for r in graded_pos)
            wrong = sum(r["relation"] == "wrong" for r in graded_pos)
            autos = sum(r["auto"] and r["level_hit"] for r in graded_pos)
            print(
                f"\n  overall: level_hit={_pct(hits, total)} ({hits}/{total}) "
                f"over_specific={_pct(over, total)} under_specific={_pct(under, total)} "
                f"wrong={_pct(wrong, total)} correct_auto_fill={_pct(autos, total)}"
            )
        if graded_neg:
            hard = sum(r["hard_fail"] for r in graded_neg)
            print(
                f"  negatives: confident_nonsense(auto_fill)={_pct(hard, len(graded_neg))} "
                f"({hard}/{len(graded_neg)})"
            )

        _sweep(graded_pos, graded_neg)
        all_dump.extend(graded_pos + graded_neg)

    if args.dump and all_dump:
        cols = list(dict.fromkeys(k for r in all_dump for k in r))
        with open(args.dump, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
            w.writeheader()
            w.writerows(all_dump)
        print(f"\nwrote {len(all_dump)} rows -> {args.dump}")


if __name__ == "__main__":
    main()
