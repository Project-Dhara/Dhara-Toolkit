"""NIC retrieval ablation env gating for ``_retrieve`` and suggest dumps."""

from __future__ import annotations

import csv
import json

import pytest

from app.services.classification import match_suggest_dump as dump
from app.services.classification.nco_pipeline import (
    _DUMP_SUGGEST_KEY,
    _retrieve,
    _tokens,
    build_index,
    normalize_text,
)
from app.services.classification.nic_retrieval_ablation import (
    ablation_applies_to_active_standard,
    nic_retrieval_ablation,
)
from app.services.classification.standard_config import NCO_2015, NIC_2025


def _row(code, title, family="2512", family_title="Software Developers"):
    return {
        "nco_code": code,
        "occupation_title": title,
        "division_code": "2",
        "division_title": "Professionals",
        "subdivision_code": "25",
        "subdivision_title": "Professionals",
        "group_code": "251",
        "group_title": family_title,
        "family_code": family,
        "family_title": family_title,
    }


def _methods_from_retrieve(index, query: str) -> set[str]:
    from app.services.classification.match_recipe import capture_match_recipe

    normalized = normalize_text(query)
    ordered, *_rest = _retrieve(index, normalized, _tokens(normalized), capture_match_recipe())
    methods: set[str] = set()
    for _idx, hits in ordered:
        for hit in hits:
            methods.add(hit["method"])
    return methods


def _active_nic(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NIC_2025,
    )


def _active_nco(monkeypatch):
    monkeypatch.setattr(
        "app.services.classification.nco_matching.get_active_config",
        lambda: NCO_2015,
    )


@pytest.fixture
def lexical_index():
    return build_index(
        [
            _row("2512.0100", "Software Developer"),
            _row("2512.0200", "Software Engineer"),
            _row("2512.0300", "Senior Programmer Analyst"),
            _row("4111.0100", "Office Clerk"),
            _row("7115.0200", "Carpenter Woodworker"),
        ]
    )


@pytest.mark.parametrize(
    ("mode", "forbidden"),
    [
        ("embedding_only", {"fuzzy", "bm25", "phrase_bm25"}),
        ("fuzzy_only", {"bm25", "phrase_bm25", "embedding", "tfidf"}),
        ("bm25_only", {"fuzzy", "phrase_bm25", "embedding", "tfidf"}),
        ("fuzzy_bm25", {"phrase_bm25", "embedding", "tfidf"}),
    ],
)
def test_retrieve_nic_ablation_gates_methods(
    monkeypatch, lexical_index, mode, forbidden,
):
    _active_nic(monkeypatch)
    monkeypatch.setenv("DHARA_NIC_RETRIEVAL_ABLATION", mode)
    methods = _methods_from_retrieve(lexical_index, "software engineer clerk")
    assert methods, "shortlist should not be empty"
    assert not methods & forbidden, f"unexpected methods {methods & forbidden} for {mode}"


def test_retrieve_hybrid_includes_multiple_legs(monkeypatch, lexical_index):
    _active_nic(monkeypatch)
    monkeypatch.delenv("DHARA_NIC_RETRIEVAL_ABLATION", raising=False)
    methods = _methods_from_retrieve(lexical_index, "software engineer clerk")
    assert "fuzzy" in methods
    assert "bm25" in methods
    assert methods & {"tfidf", "embedding"}


def test_nco_ignores_ablation_env(monkeypatch, lexical_index):
    _active_nco(monkeypatch)
    monkeypatch.setenv("DHARA_NIC_RETRIEVAL_ABLATION", "fuzzy_only")
    assert ablation_applies_to_active_standard() is False
    methods = _methods_from_retrieve(lexical_index, "software engineer clerk")
    assert "bm25" in methods
    assert "fuzzy" in methods


def test_invalid_ablation_env_treated_as_hybrid(monkeypatch):
    monkeypatch.setenv("DHARA_NIC_RETRIEVAL_ABLATION", "not_a_mode")
    assert nic_retrieval_ablation() == "hybrid"


def test_dump_writes_under_ablation_subfolder(tmp_path, monkeypatch):
    _active_nic(monkeypatch)
    monkeypatch.setenv("DHARA_DUMP_NCO_MATCHES", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("DHARA_NIC_RETRIEVAL_ABLATION", "bm25_only")
    matches = {
        "Growing of rice": {
            "code": "0112",
            "title": "Growing of rice",
            "level": "class",
            "score": 0.88,
            _DUMP_SUGGEST_KEY: [
                {"rank": 1, "code": "0112", "title": "Growing of rice", "level": "class", "score": 0.88},
            ],
        }
    }
    path = dump.maybe_dump_match_suggestions(
        matches,
        standard_key="nic_2025",
        source="test",
    )
    assert path is not None
    assert "ablation" in path.parts
    assert "bm25_only" in path.parts
    row = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert row["retrieval_ablation"] == "bm25_only"
    with path.with_suffix(".csv").open(encoding="utf-8", newline="") as fh:
        csv_row = next(csv.DictReader(fh))
    assert csv_row["retrieval_ablation"] == "bm25_only"