#!/usr/bin/env python3
"""Run NIC matching against a labelled calibration CSV (NIC only — not NCO).

Reads gold rows (e.g. ``data/eval/NIC_Calibration_400.csv``), loads ``nic_2025``
or ``nic_2008`` from the DB, scores each ``input_text`` with the same local
pipeline as Suggest (no LLM), and writes:

* ``eval_summary_{run_id}.csv`` — one row per input (outcomes, primary, gold@k)
* ``eval_candidates_{run_id}.csv`` — one row per suggestion (full list)
* ``eval_metrics_{run_id}.json`` — confusion matrix + headline metrics

Examples::

    cd backend
    DHARA_DATA_DIR=./data python -m scripts.run_nic_calibration \\
      --input data/eval/NIC_Calibration_400.csv \\
      --standard nic_2025 \\
      --run-id hybrid_v2

    # Smoke test first 20 rows:
    python -m scripts.run_nic_calibration --limit 20 --run-id smoke
"""

from __future__ import annotations

import argparse
import ast
import csv
import json
import os
import sys
import time
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any, Optional


_VALID_OUTCOMES = frozenset({
    "code", "needs_review", "unmatched", "not_an_industry",
})
_NIC_STANDARDS = frozenset({"nic_2008", "nic_2025"})


def _backend_root() -> Path:
    return Path(__file__).resolve().parents[1]


def _parse_alternatives(raw: Any) -> list[str]:
    s = (str(raw) if raw is not None else "").strip()
    if not s or s == "[]":
        return []
    try:
        val = json.loads(s)
    except json.JSONDecodeError:
        try:
            val = ast.literal_eval(s)
        except (SyntaxError, ValueError):
            return [p.strip() for p in s.split(";") if p.strip()]
    if isinstance(val, list):
        return [str(x).strip() for x in val if str(x).strip()]
    if val is None:
        return []
    return [str(val).strip()] if str(val).strip() else []


def _normalize_level(level: Any) -> str:
    s = str(level or "").strip().lower().replace(" ", "_").replace("-", "_")
    aliases = {
        "sub_class": "subclass",
        "subclass": "subclass",
        "class": "class",
        "group": "group",
        "division": "division",
        "section": "section",
        "occupation": "subclass",
        "family": "class",
        "subdivision": "division",
    }
    return aliases.get(s, s)


def _predicted_outcome(match: Optional[dict]) -> str:
    if not match or not isinstance(match, dict):
        return "unmatched"
    status = str(match.get("status") or "").strip().lower()
    if status == "not_an_occupation":
        return "not_an_industry"
    if status == "unmatched":
        return "unmatched"
    code = str(match.get("code") or match.get("nco_code") or "").strip()
    if not code:
        return "unmatched"
    if status in ("exact_match", "alias_match", "auto_matched") and match.get("auto_fill"):
        return "code"
    if match.get("auto_fill") and str(match.get("confidence") or "").lower() == "high":
        return "code"
    if status in ("needs_review",) or match.get("needs_manual_review") or match.get("ambiguous"):
        return "needs_review"
    if str(match.get("confidence") or "").lower() in ("medium", "low"):
        return "needs_review"
    if status in ("exact_match", "alias_match", "auto_matched"):
        return "code"
    return "needs_review"


def _candidate_rows(match: Optional[dict]) -> list[dict[str, Any]]:
    """Primary + dump shortlist + candidates/alternatives, deduped by code."""
    from app.services.classification.match_signal_export import (
        SIGNAL_CSV_FIELDS,
        signal_fields_from_scored_item,
    )

    if not match or not isinstance(match, dict):
        return []
    picks: list[dict[str, Any]] = []
    seen: set[str] = set()

    def push(item: Any, *, source: str) -> None:
        if not isinstance(item, dict):
            return
        code = str(item.get("code") or item.get("nco_code") or "").strip()
        if not code or code in seen:
            return
        seen.add(code)
        score = item.get("score")
        if score is None:
            score = item.get("confidence_score")
        row = {
            "rank": len(picks) + 1,
            "code": code,
            "level": _normalize_level(item.get("level")),
            "title": item.get("title") or item.get("occupation_title") or "",
            "score": float(score) if score is not None else "",
            "source": source,
        }
        # Dump rows already carry signals; thin chips get empty cells.
        signals = {k: item.get(k, "") for k in SIGNAL_CSV_FIELDS}
        if any(signals.get(k) not in (None, "") for k in ("semantic", "lexical", "fuzzy", "rerank")):
            for k in SIGNAL_CSV_FIELDS:
                row[k] = signals.get(k, "")
        else:
            row.update(signal_fields_from_scored_item(item))
        picks.append(row)

    dump = match.get("_dump_suggestions")
    if isinstance(dump, list) and dump:
        for item in dump:
            push(item, source="dump")
    else:
        primary = {
            "code": match.get("code") or match.get("nco_code"),
            "level": match.get("level"),
            "title": match.get("title") or match.get("occupation_title"),
            "score": match.get("score"),
        }
        push(primary, source="primary")
        for item in match.get("candidates") or []:
            push(item, source="candidates")
        for item in match.get("alternatives") or []:
            push(item, source="alternatives")
    return picks


def _gold_codes(row: dict) -> set[str]:
    codes = set()
    ec = str(row.get("expected_code") or "").strip()
    if ec:
        codes.add(ec)
    codes.update(_parse_alternatives(row.get("acceptable_alternatives")))
    return codes


def _map_outcome_for_matrix(predicted: str) -> str:
    return predicted if predicted in _VALID_OUTCOMES else "unmatched"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input",
        default="data/eval/NIC_Calibration_400.csv",
        help="Calibration CSV path (relative to backend/ or absolute)",
    )
    parser.add_argument(
        "--standard",
        default="nic_2025",
        choices=sorted(_NIC_STANDARDS),
        help="NIC config_key only (default nic_2025)",
    )
    parser.add_argument("--run-id", default="", help="Label for this run (default: timestamp)")
    parser.add_argument(
        "--out-dir",
        default="",
        help="Output directory (default: data/eval/runs/{run_id})",
    )
    parser.add_argument("--limit", type=int, default=0, help="Score only first N rows (0 = all)")
    parser.add_argument(
        "--top-k",
        type=int,
        default=10,
        help="Max candidates written per input (default 10)",
    )
    args = parser.parse_args(argv)

    if args.standard not in _NIC_STANDARDS:
        print(f"Refusing non-NIC standard {args.standard!r}", file=sys.stderr)
        return 2

    backend_root = _backend_root()
    if not (os.environ.get("DHARA_DATA_DIR") or "").strip():
        os.environ["DHARA_DATA_DIR"] = str(backend_root / "data")
    # Attach dump shortlist (top 10) on match payloads for candidate export.
    os.environ.setdefault("DHARA_DUMP_NCO_MATCHES", "1")
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))

    input_path = Path(args.input)
    if not input_path.is_absolute():
        input_path = backend_root / input_path
    if not input_path.is_file():
        print(f"Input not found: {input_path}", file=sys.stderr)
        return 2

    run_id = (args.run_id or "").strip() or time.strftime("nic_%Y%m%dT%H%M%S")
    out_dir = Path(args.out_dir) if args.out_dir else (
        backend_root / "data" / "eval" / "runs" / run_id
    )
    if not out_dir.is_absolute():
        out_dir = backend_root / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    from app.db.session import dbapi_connection, session_scope
    from app.services.classification import nco_matching as nm
    from app.services.classification.nco_matching import (
        apply_canonical_levels_to_match,
        get_active_config,
        is_non_occupation_aggregate,
        is_non_occupation_status,
        not_an_occupation_result,
        validate_and_rebuild_hierarchy,
    )
    from app.services.classification.nco_pipeline import (
        clear_index_cache,
        finalize_review_pick_list,
        get_index,
        load_enrichment_aliases,
        rank_occupation,
    )
    from app.services.standards.classification_standards import (
        list_standards,
        load_standard_for_matching,
    )

    with input_path.open(encoding="utf-8", newline="") as fh:
        gold_rows = list(csv.DictReader(fh))
    if args.limit and args.limit > 0:
        gold_rows = gold_rows[: args.limit]

    print(f"Input: {input_path} ({len(gold_rows)} rows)")
    print(f"Standard: {args.standard}  run_id={run_id}")
    print(f"Out: {out_dir}")

    summary_path = out_dir / f"eval_summary_{run_id}.csv"
    cand_path = out_dir / f"eval_candidates_{run_id}.csv"
    metrics_path = out_dir / f"eval_metrics_{run_id}.json"
    jsonl_path = out_dir / f"eval_{run_id}.jsonl"

    summary_fields = [
        "run_id", "row_id", "input_text", "expected_outcome", "predicted_outcome",
        "expected_code", "expected_level", "best_candidate_code", "best_candidate_level",
        "best_candidate_score", "status", "confidence", "auto_fill",
        "gold_at_1", "gold_at_5", "gold_at_10", "score_margin",
        "match_ok", "latency_ms", "standard",
    ]
    from app.services.classification.match_signal_export import SIGNAL_CSV_FIELDS

    cand_fields = [
        "run_id", "row_id", "input_text", "rank", "code", "level", "title",
        "score",
        *SIGNAL_CSV_FIELDS,
        "source", "is_primary", "is_gold",
    ]

    confusion: dict[str, Counter] = defaultdict(Counter)
    n_pos_code = 0
    n_primary_ok = 0
    n_at_1 = n_at_5 = n_at_10 = 0

    t_all = time.perf_counter()
    with session_scope() as session:
        conn = dbapi_connection(session)
        standards = list_standards(conn)
        by_key = {
            str(r.get("config_key") or "").strip(): int(r["id"])
            for r in standards
            if r.get("config_key") and r.get("id") is not None
        }
        std_id = by_key.get(args.standard)
        if std_id is None:
            print(
                f"Standard {args.standard!r} not in classification_standards. "
                f"Known: {sorted(by_key)}",
                file=sys.stderr,
            )
            return 1

        clear_index_cache()
        load_standard_for_matching(conn, std_id)
        active = str(getattr(get_active_config(), "id", "") or "")
        if not active.startswith("nic_"):
            print(f"Active config is {active!r}, expected NIC — aborting", file=sys.stderr)
            return 1
        print(f"Loaded {active} (db id={std_id})")
        from app.services.classification.match_recipe import capture_match_recipe

        recipe = capture_match_recipe()

        leaf_rows = nm._load_all_codes(conn)  # noqa: SLF001
        aliases = load_enrichment_aliases(conn) if leaf_rows else []
        index = get_index(leaf_rows, extra_aliases=aliases) if leaf_rows else None
        if not index:
            print("Empty NIC index — aborting", file=sys.stderr)
            return 1

        with summary_path.open("w", encoding="utf-8", newline="") as sum_fh, \
                cand_path.open("w", encoding="utf-8", newline="") as cand_fh, \
                jsonl_path.open("w", encoding="utf-8") as jl_fh:
            sum_w = csv.DictWriter(sum_fh, fieldnames=summary_fields)
            cand_w = csv.DictWriter(cand_fh, fieldnames=cand_fields)
            sum_w.writeheader()
            cand_w.writeheader()

            for i, grow in enumerate(gold_rows, start=1):
                row_id = str(grow.get("row_id") or f"row_{i}").strip()
                text = str(grow.get("input_text") or "").strip()
                expected_outcome = str(grow.get("expected_outcome") or "").strip()
                expected_code = str(grow.get("expected_code") or "").strip()
                gold = _gold_codes(grow)
                t0 = time.perf_counter()
                match: Optional[dict] = None
                try:
                    if not text:
                        match = None
                    elif is_non_occupation_status(text) or is_non_occupation_aggregate(text):
                        match = not_an_occupation_result(text)
                    else:
                        ranked = rank_occupation(text, index, context=None, recipe=recipe)
                        if ranked:
                            ranked = validate_and_rebuild_hierarchy(ranked, conn=conn)
                            ranked = finalize_review_pick_list(ranked, recipe=recipe)
                            ranked = apply_canonical_levels_to_match(ranked, config=recipe.suggest_config)
                            ranked.pop("needs_llm", None)
                        match = ranked
                except Exception as exc:
                    print(f"  FAIL {row_id}: {exc}", file=sys.stderr)
                    match = None
                latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)

                predicted = _map_outcome_for_matrix(_predicted_outcome(match))
                cands = _candidate_rows(match)[: max(1, args.top_k)]
                best_code = str((match or {}).get("code") or (match or {}).get("nco_code") or "").strip()
                if not best_code and cands:
                    best_code = cands[0]["code"]
                best_level = _normalize_level((match or {}).get("level"))
                if (not best_level or best_level == "none") and cands:
                    best_level = cands[0].get("level") or ""
                best_score = (match or {}).get("score")
                if best_score is None and cands and cands[0].get("score") != "":
                    best_score = cands[0]["score"]

                scores = [
                    float(c["score"]) for c in cands
                    if c.get("score") != "" and c.get("score") is not None
                ]
                margin = ""
                if len(scores) >= 2:
                    margin = round(scores[0] - scores[1], 4)

                codes_in_list = [c["code"] for c in cands]
                gold_at_1 = bool(gold and codes_in_list[:1] and codes_in_list[0] in gold)
                gold_at_5 = bool(gold and any(c in gold for c in codes_in_list[:5]))
                gold_at_10 = bool(gold and any(c in gold for c in codes_in_list[:10]))
                match_ok = bool(gold and best_code in gold)

                if expected_outcome == "code" and gold:
                    n_pos_code += 1
                    if match_ok:
                        n_primary_ok += 1
                    if gold_at_1:
                        n_at_1 += 1
                    if gold_at_5:
                        n_at_5 += 1
                    if gold_at_10:
                        n_at_10 += 1

                exp_key = expected_outcome if expected_outcome in _VALID_OUTCOMES else "unmatched"
                confusion[exp_key][predicted] += 1

                summary = {
                    "run_id": run_id,
                    "row_id": row_id,
                    "input_text": text,
                    "expected_outcome": expected_outcome,
                    "predicted_outcome": predicted,
                    "expected_code": expected_code,
                    "expected_level": grow.get("expected_level") or "",
                    "best_candidate_code": best_code,
                    "best_candidate_level": best_level,
                    "best_candidate_score": best_score if best_score is not None else "",
                    "status": (match or {}).get("status") or "",
                    "confidence": (match or {}).get("confidence") or "",
                    "auto_fill": (match or {}).get("auto_fill"),
                    "gold_at_1": gold_at_1 if gold else "",
                    "gold_at_5": gold_at_5 if gold else "",
                    "gold_at_10": gold_at_10 if gold else "",
                    "score_margin": margin,
                    "match_ok": match_ok if gold else "",
                    "latency_ms": latency_ms,
                    "standard": active,
                }
                sum_w.writerow(summary)

                from app.services.classification.match_signal_export import SIGNAL_CSV_FIELDS as _SIG_COLS

                for c in cands:
                    row_out = {
                        "run_id": run_id,
                        "row_id": row_id,
                        "input_text": text,
                        "rank": c["rank"],
                        "code": c["code"],
                        "level": c["level"],
                        "title": c["title"],
                        "score": c["score"],
                        "source": c["source"],
                        "is_primary": c["code"] == best_code,
                        "is_gold": c["code"] in gold if gold else False,
                    }
                    for key in _SIG_COLS:
                        row_out[key] = c.get(key, "")
                    cand_w.writerow(row_out)

                jl_fh.write(json.dumps({
                    **summary,
                    "acceptable_alternatives": sorted(gold - ({expected_code} if expected_code else set())),
                    "top_k_candidates": cands,
                }, ensure_ascii=False, default=str) + "\n")

                if i % 50 == 0 or i == len(gold_rows):
                    print(f"  … {i}/{len(gold_rows)}")

    elapsed = round(time.perf_counter() - t_all, 2)
    labels = ["code", "needs_review", "unmatched", "not_an_industry"]
    matrix = {
        exp: {pred: int(confusion[exp][pred]) for pred in labels}
        for exp in labels
    }
    try:
        from app.services.classification.nic_retrieval_ablation import (
            effective_retrieval_ablation,
            nic_retrieval_ablation_raw,
        )

        ablation_effective = effective_retrieval_ablation()
        ablation_raw = nic_retrieval_ablation_raw()
    except Exception:
        ablation_effective = "hybrid"
        ablation_raw = (os.environ.get("DHARA_NIC_RETRIEVAL_ABLATION") or "").strip() or "hybrid"

    metrics = {
        "run_id": run_id,
        "standard": args.standard,
        "n_rows": len(gold_rows),
        "elapsed_sec": elapsed,
        "retrieval_ablation": ablation_effective,
        "retrieval_ablation_env": ablation_raw,
        "confusion_matrix": matrix,
        "outcome_accuracy": round(
            sum(matrix[o][o] for o in labels) / max(1, len(gold_rows)), 4
        ),
        "pos_code_rows": n_pos_code,
        "primary_accuracy_on_pos_code": round(n_primary_ok / max(1, n_pos_code), 4),
        "gold_at_1_on_pos_code": round(n_at_1 / max(1, n_pos_code), 4),
        "gold_at_5_on_pos_code": round(n_at_5 / max(1, n_pos_code), 4),
        "gold_at_10_on_pos_code": round(n_at_10 / max(1, n_pos_code), 4),
        "paths": {
            "summary": str(summary_path),
            "candidates": str(cand_path),
            "jsonl": str(jsonl_path),
            "metrics": str(metrics_path),
        },
    }
    metrics_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    print()
    print(f"Done in {elapsed}s")
    print(f"Summary:    {summary_path}")
    print(f"Candidates: {cand_path}")
    print(f"JSONL:      {jsonl_path}")
    print(f"Metrics:    {metrics_path}")
    print(f"Outcome accuracy: {metrics['outcome_accuracy']}")
    if n_pos_code:
        print(
            f"POS code primary accuracy: {metrics['primary_accuracy_on_pos_code']}  "
            f"gold@1={metrics['gold_at_1_on_pos_code']}  "
            f"gold@5={metrics['gold_at_5_on_pos_code']}"
        )
    print("Confusion (expected × predicted):")
    print(" " * 16 + "  ".join(f"{p[:10]:>10}" for p in labels))
    for exp in labels:
        print(f"{exp:16}" + "  ".join(f"{matrix[exp][p]:10}" for p in labels))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
