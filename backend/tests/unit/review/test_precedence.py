"""One precedence rule: extraction result < persisted pdf_tables < review."""
from __future__ import annotations

import pytest

from app.services.ingestion.review_tables import (
    REVIEW_OVERLAY_KEYS,
    apply_review_overlay,
    compose_review_table,
    sanitize_review_overlay,
)

RESULT = {
    "table_id": "1-0",
    "dataset_id": "DS_1",
    "page": 1,
    "bbox": [0, 0, 10, 10],
    "source_type": "pdf",
    "source_filename": "a.pdf",
    "title": "Result title",
    "rows": [["r"]],
    "columns": [{"name": "R"}],
    "classification": {"domain": "result"},
    "cell_merges": [],
    "cell_merges_explicit": False,
    "human_review_needed": True,
    "human_review_reason": "result",
    "semantic_status": "result",
}
PERSISTED = {
    **RESULT,
    "title": "Persisted title",
    "rows": [["p"]],
    "columns": [{"name": "P"}],
    "classification": {"domain": "persisted"},
    "cell_merges": [{"row": 0, "col": 0, "rowspan": 1, "colspan": 1}],
    "cell_merges_explicit": True,
    "human_review_needed": False,
    "human_review_reason": "persisted",
    "semantic_status": "persisted",
}
REVIEW = {
    "title": "Review title",
    "rows": [["v"]],
    "columns": [{"name": "V"}],
    "classification": {"domain": "review"},
    "cell_merges": [{"row": 0, "col": 0, "rowspan": 2, "colspan": 1}],
    "cell_merges_explicit": False,
    "human_review_needed": True,
    "human_review_reason": "review",
    "semantic_status": "review",
}


def test_overlay_keys_cover_editor_fields():
    assert set(REVIEW_OVERLAY_KEYS) == {
        "title", "rows", "columns", "classification", "cell_merges",
        "cell_merges_explicit", "human_review_needed", "human_review_reason",
        "semantic_status",
    }


@pytest.mark.parametrize("key", REVIEW_OVERLAY_KEYS)
def test_review_beats_persisted_beats_result(key):
    assert compose_review_table(RESULT, None, None)[key] == RESULT[key]
    assert compose_review_table(RESULT, PERSISTED, None)[key] == PERSISTED[key]
    assert compose_review_table(RESULT, PERSISTED, REVIEW)[key] == REVIEW[key]


@pytest.mark.parametrize("key", REVIEW_OVERLAY_KEYS)
def test_review_missing_key_keeps_persisted(key):
    review = {k: v for k, v in REVIEW.items() if k != key}
    assert compose_review_table(RESULT, PERSISTED, review)[key] == PERSISTED[key]


@pytest.mark.parametrize("key", ["rows", "columns", "cell_merges"])
def test_null_or_wrong_type_lists_ignored(key):
    assert compose_review_table(None, PERSISTED, {key: None})[key] == PERSISTED[key]
    assert compose_review_table(None, PERSISTED, {key: "nope"})[key] == PERSISTED[key]


def test_title_null_and_empty_merges_apply():
    out = compose_review_table(None, PERSISTED, {"title": None, "cell_merges": []})
    assert out["title"] is None
    assert out["cell_merges"] == []


@pytest.mark.parametrize("key,value", [
    ("table_id", "9-9"),
    ("dataset_id", "OTHER"),
    ("page", 7),
    ("bbox", [1, 2, 3, 4]),
    ("source_type", "csv"),
    ("source_filename", "evil.pdf"),
])
def test_provenance_ids_page_bbox_not_changed_by_review(key, value):
    out = compose_review_table(None, PERSISTED, {key: value})
    assert out[key] == PERSISTED[key]
    assert key not in sanitize_review_overlay({key: value})


def test_review_meta_keys_never_copied():
    review = {"title": "X", "review_rev": 4, "_ordering": {"seqs": {"a": 1}}, "rev_protected": True, "cache_stale": True}
    out = apply_review_overlay(dict(PERSISTED), review)
    assert out["title"] == "X"
    assert out["review_rev"] == 4
    for meta in ("_ordering", "rev_protected", "cache_stale"):
        assert meta not in out


def test_composing_composed_row_is_noop():
    once = compose_review_table(RESULT, PERSISTED, REVIEW)
    twice = compose_review_table(None, once, REVIEW)
    assert twice == once


def test_no_review_returns_base_unchanged():
    assert compose_review_table(None, PERSISTED, None) == PERSISTED
    assert compose_review_table(RESULT, None, None) == RESULT
