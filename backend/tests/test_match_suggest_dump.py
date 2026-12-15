"""Optional Suggest match JSONL/CSV dump (env-gated; does not affect match quality)."""

from __future__ import annotations

import csv
import json

from app.services.classification import match_suggest_dump as dump
from app.services.classification.nco_pipeline import (
    _DUMP_SUGGEST_KEY,
    finalize_review_pick_list,
)


def test_dump_disabled_by_default(tmp_path, monkeypatch):
    monkeypatch.delenv("DHARA_DUMP_NCO_MATCHES", raising=False)
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matches = {
        "Carpenter": {
            "code": "7115",
            "score": 0.9,
            "confidence": "high",
            _DUMP_SUGGEST_KEY: [{"rank": 1, "code": "7115", "score": 0.9}],
        }
    }
    path = dump.maybe_dump_match_suggestions(matches, source="test")
    assert path is None
    assert not list(tmp_path.rglob("*.jsonl"))
    assert not list(tmp_path.rglob("*.csv"))
    assert _DUMP_SUGGEST_KEY not in matches["Carpenter"]


def test_dump_writes_separate_nco_and_nic_files(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_DUMP_NCO_MATCHES", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    top10 = [
        {"rank": i, "code": f"c{i}", "title": f"T{i}", "level": "occupation", "score": round(1.0 - i * 0.05, 3)}
        for i in range(1, 11)
    ]
    nco_matches = {
        "Carpenter": {
            "code": "c1",
            "title": "T1",
            "level": "occupation",
            "score": 0.95,
            "confidence": "medium",
            "status": "needs_review",
            "auto_fill": False,
            "candidates": top10[:5],
            "alternatives": top10[1:5],
            _DUMP_SUGGEST_KEY: top10,
        }
    }
    nic_matches = {
        "Growing of rice": {
            "code": "0112",
            "title": "Growing of rice",
            "level": "class",
            "score": 0.88,
            "confidence": "high",
            "status": "auto_matched",
            "auto_fill": True,
            _DUMP_SUGGEST_KEY: [
                {"rank": 1, "code": "0112", "title": "Growing of rice", "level": "class", "score": 0.88},
                {"rank": 2, "code": "011201", "title": "Growing of paddy", "level": "subclass", "score": 0.7},
            ],
        }
    }

    nco_path = dump.maybe_dump_match_suggestions(
        nco_matches,
        standard_id=1,
        standard_key="nco_2015",
        context={"column": "Occupation"},
        source="test",
    )
    nic_path = dump.maybe_dump_match_suggestions(
        nic_matches,
        standard_id=2,
        standard_key="nic_2025",
        context={"column": "Industry"},
        source="test",
    )

    assert nco_path is not None and nco_path.name.startswith("suggestions_nco_2015_")
    assert nco_path.suffix == ".jsonl"
    assert nic_path is not None and nic_path.name.startswith("suggestions_nic_2025_")
    assert nic_path.suffix == ".jsonl"
    assert nco_path != nic_path
    assert nco_path.with_suffix(".csv").is_file()
    assert nic_path.with_suffix(".csv").is_file()

    nco_rows = [json.loads(line) for line in nco_path.read_text(encoding="utf-8").splitlines() if line]
    assert nco_rows[0]["standard_key"] == "nco_2015"
    assert len(nco_rows[0]["suggestions"]) == 10

    nic_rows = [json.loads(line) for line in nic_path.read_text(encoding="utf-8").splitlines() if line]
    assert nic_rows[0]["standard_key"] == "nic_2025"
    assert nic_rows[0]["source_value"] == "Growing of rice"

    with nco_path.with_suffix(".csv").open(encoding="utf-8", newline="") as fh:
        nco_csv = list(csv.DictReader(fh))
    assert all(r["standard_key"] == "nco_2015" for r in nco_csv)
    assert len(nco_csv) == 10

    with nic_path.with_suffix(".csv").open(encoding="utf-8", newline="") as fh:
        nic_csv = list(csv.DictReader(fh))
    assert all(r["standard_key"] == "nic_2025" for r in nic_csv)
    assert len(nic_csv) == 2
    assert _DUMP_SUGGEST_KEY not in nco_matches["Carpenter"]
    assert _DUMP_SUGGEST_KEY not in nic_matches["Growing of rice"]

    again = dump.maybe_dump_match_suggestions(
        {"Wheat": {"code": "01111", "title": "Growing of wheat", "level": "subclass", "score": 1.0}},
        standard_key="nic_2025",
        source="test",
    )
    assert again is not None and again != nic_path
    assert again.name.startswith("suggestions_nic_2025_")


def test_finalize_keeps_ui_at_five_but_dump_top_ten(monkeypatch):
    monkeypatch.setenv("DHARA_DUMP_NCO_MATCHES", "1")
    pool = [
        {
            "level": "occupation",
            "code": f"{7000 + i}",
            "title": f"Job {i}",
            "score": 1.0 - i * 0.03,
            "doc": {"row": {}},
        }
        for i in range(12)
    ]
    result = {
        "code": "7000",
        "title": "Job 0",
        "level": "occupation",
        "score": 1.0,
        "confidence": "medium",
        "status": "needs_review",
        "needs_manual_review": True,
        "auto_fill": False,
        "alternatives": [],
        "candidates": [],
    }
    out = finalize_review_pick_list(result, scored_pool=pool)
    assert out is not None
    ui_n = len(out.get("candidates") or [])
    assert ui_n <= 6
    dump_list = out.get(_DUMP_SUGGEST_KEY) or []
    assert len(dump_list) == 10
    assert dump_list[0]["code"] == "7000"
    assert len(dump_list) > ui_n
