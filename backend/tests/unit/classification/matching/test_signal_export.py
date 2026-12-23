"""Observability-only signal flatten for dumps / calibration CSV."""

from __future__ import annotations

from app.services.classification.match_signal_export import (
    SIGNAL_CSV_FIELDS,
    signal_fields_from_scored_item,
)
from app.services.classification.nco_pipeline import (
    _DUMP_SUGGEST_KEY,
    _build_dump_suggestions,
    finalize_review_pick_list,
)


def test_signal_fields_from_scored_item_maps_signals_and_evidence():
    item = {
        "code": "0112",
        "score": 0.525,
        "semantic": 0.61,
        "lexical": 0.4,
        "fuzzy": 0.35,
        "signals": {
            "semantic": 0.61,
            "rerank": 0.55,
            "lexical": 0.4,
            "alias": 0.0,
            "context": 0.1,
            "hierarchy": 0.05,
        },
        "methods": ["bm25", "embedding", "lexical_rerank"],
        "evidence": {"recall": 0.67, "precision": 0.5},
    }
    out = signal_fields_from_scored_item(item)
    assert tuple(out.keys()) == SIGNAL_CSV_FIELDS
    assert out["semantic"] == 0.61
    assert out["lexical"] == 0.4
    assert out["fuzzy"] == 0.35
    assert out["rerank"] == 0.55
    assert out["alias"] == 0.0
    assert out["context"] == 0.1
    assert out["hierarchy"] == 0.05
    assert out["methods"] == "bm25;embedding;lexical_rerank"
    assert out["evidence_recall"] == 0.67
    assert out["evidence_precision"] == 0.5


def test_signal_fields_empty_for_thin_item():
    out = signal_fields_from_scored_item({"code": "0112", "score": 0.5, "title": "X"})
    for key in SIGNAL_CSV_FIELDS:
        assert out[key] == ""


def test_build_dump_suggestions_includes_signals_from_pool(monkeypatch):
    monkeypatch.setenv("DHARA_DUMP_NCO_MATCHES", "1")
    result = {
        "level": "occupation",
        "code": "465302",
        "title": "Wholesale machinery",
        "score": 0.541,
        "status": "needs_review",
        "confidence": "medium",
        "auto_fill": False,
        "needs_manual_review": True,
        "alternatives": [],
    }
    pool = [
        {
            "level": "occupation",
            "code": "465302",
            "title": "Wholesale machinery",
            "score": 0.541,
            "semantic": 0.7,
            "lexical": 0.2,
            "fuzzy": 0.15,
            "signals": {
                "semantic": 0.7,
                "rerank": 0.3,
                "lexical": 0.2,
                "alias": 0.0,
                "context": 0.0,
                "hierarchy": 0.0,
            },
            "methods": ["embedding"],
            "evidence": {"recall": 0.2, "precision": 0.1},
            "doc": {"row": {}},
        },
        {
            "level": "family",
            "code": "0112",
            "title": "Growing of rice",
            "score": 0.525,
            "semantic": 0.3,
            "lexical": 0.6,
            "fuzzy": 0.5,
            "signals": {
                "semantic": 0.3,
                "rerank": 0.5,
                "lexical": 0.6,
                "alias": 0.0,
                "context": 0.0,
                "hierarchy": 0.05,
            },
            "methods": ["bm25", "fuzzy"],
            "evidence": {"recall": 0.8, "precision": 0.7},
            "doc": {"row": {}},
        },
    ]
    from app.services.classification.match_recipe import capture_match_recipe

    dump = _build_dump_suggestions(result, pool, capture_match_recipe())
    assert dump
    by_code = {d["code"]: d for d in dump}
    assert by_code["465302"]["semantic"] == 0.7
    assert by_code["465302"]["lexical"] == 0.2
    assert by_code["465302"]["score"] == 0.541  # unchanged
    assert "0112" in by_code
    assert by_code["0112"]["lexical"] == 0.6
    assert by_code["0112"]["methods"] == "bm25;fuzzy"


def test_finalize_still_strips_dump_from_api_path_when_env_off(monkeypatch):
    monkeypatch.delenv("DHARA_DUMP_NCO_MATCHES", raising=False)
    result = {
        "level": "occupation",
        "code": "011101",
        "title": "Growing of wheat",
        "score": 1.0,
        "status": "exact_match",
        "confidence": "high",
        "auto_fill": True,
        "needs_manual_review": False,
        _DUMP_SUGGEST_KEY: [{"code": "011101", "score": 1.0, "semantic": 0.9}],
    }
    out = finalize_review_pick_list(result, scored_pool=None)
    assert _DUMP_SUGGEST_KEY not in (out or {})


def test_calibration_candidate_rows_include_signal_columns():
    from scripts.run_nic_calibration import _candidate_rows

    match = {
        "code": "465302",
        "level": "occupation",
        "title": "Wholesale",
        "score": 0.541,
        "_dump_suggestions": [
            {
                "rank": 1,
                "code": "465302",
                "level": "occupation",
                "title": "Wholesale",
                "score": 0.541,
                "semantic": 0.7,
                "lexical": 0.2,
                "fuzzy": 0.15,
                "rerank": 0.3,
                "alias": 0.0,
                "context": 0.0,
                "hierarchy": 0.0,
                "methods": "embedding",
                "evidence_recall": 0.2,
                "evidence_precision": 0.1,
            },
            {
                "rank": 2,
                "code": "0112",
                "level": "family",
                "title": "Growing of rice",
                "score": 0.525,
                "semantic": 0.3,
                "lexical": 0.6,
                "fuzzy": 0.5,
                "rerank": 0.5,
                "alias": "",
                "context": "",
                "hierarchy": 0.05,
                "methods": "bm25;fuzzy",
                "evidence_recall": 0.8,
                "evidence_precision": 0.7,
            },
        ],
    }
    rows = _candidate_rows(match)
    assert len(rows) == 2
    assert rows[0]["semantic"] == 0.7
    assert rows[1]["lexical"] == 0.6
    for key in SIGNAL_CSV_FIELDS:
        assert key in rows[0]
