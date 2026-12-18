"""Saved table edits reach /result, Continue (pdf_tables) and readers — all formats.

Runs the real PATCH route handler, review store, Continue service and compose
rules against the in-memory row-locked store in ``review_fakes``.
"""
from __future__ import annotations

import copy

import pytest

from tests.support import review_fakes as rf

SOURCE_TYPES = ["pdf", "excel", "xls", "csv"]
TID = "1-0"
JOINED = [
    ["Metal products", "10", "120"],
    ["Machinery & Transport", "4", "50"],
    ["Food products", "7", "80"],
]


@pytest.fixture
def store(monkeypatch):
    s = rf.install(monkeypatch, rf.FakeStore())
    yield s


@pytest.fixture
def job_id(store, request):
    source = getattr(request, "param", "pdf")
    jid = f"job-{source}-{id(request)}"
    rf.register_job(store, rf.make_job(jid, source_type=source))
    yield jid
    rf.forget_job(jid)


def _rev_patch(job_id, payload, *, base_rev, seq, cid="tab-x"):
    return rf.patch(
        job_id,
        TID,
        {**payload, "base_rev": base_rev, "edit_seq": seq, "client_instance_id": cid},
        headers=rf.PROTOCOL_HEADERS,
    )


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_patch_before_continue_lands_in_reviews_and_result(store, job_id):
    status, body = _rev_patch(job_id, {"rows": JOINED}, base_rev=0, seq=1)
    assert status == 200 and body["ok"] is True and body["review_rev"] == 1
    assert body["cache_synced"] is True
    assert store.reviews(job_id)[TID]["rows"] == JOINED
    assert not store.tables, "no pdf_tables row is written before Continue"
    table = rf.table_by_id(rf.result_tables(job_id), TID)
    assert table["rows"] == JOINED
    assert table["review_rev"] == 1


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_patch_after_continue_updates_pdf_tables(store, job_id):
    rf.continue_(job_id)
    assert store.row(job_id, TID).source_rows == rf.default_table()["rows"]

    status, body = _rev_patch(job_id, {"rows": JOINED, "title": "Edited"}, base_rev=0, seq=1)
    assert status == 200 and body["cache_synced"] is True
    row = store.row(job_id, TID)
    assert row.source_rows == JOINED
    assert row.title == "Edited"
    assert row.cache_rev == body["review_rev"]

    from app.workers.extraction_jobs import _get_pdf_job, _pdf_tables_from_job

    composed = rf.table_by_id(_pdf_tables_from_job(_get_pdf_job(job_id)), TID)
    assert composed["rows"] == JOINED
    assert composed["title"] == "Edited"


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_stale_pdf_tables_row_gets_newer_review(store, job_id):
    rf.continue_(job_id)
    # Legacy job: review newer than the cached row (write-through never ran).
    store.jobs[job_id]["reviews"][TID] = {"rows": JOINED, "review_rev": 3}
    from app.workers.extraction_jobs import _get_pdf_job

    _get_pdf_job(job_id)["reviews"] = copy.deepcopy(store.jobs[job_id]["reviews"])
    assert store.row(job_id, TID).source_rows != JOINED
    table = rf.table_by_id(rf.result_tables(job_id), TID)
    assert table["rows"] == JOINED


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_continue_overlay_with_cell_merges_round_trips(store, job_id):
    merges = [{"row": 1, "col": 0, "rowspan": 2, "colspan": 1}]
    overlay = [{
        "table_id": TID,
        "review_rev": 0,
        "rows": JOINED,
        "cell_merges": merges,
        "cell_merges_explicit": True,
    }]
    out = rf.continue_(job_id, overlay)
    assert out["stale_tables"] == []
    assert store.reviews(job_id)[TID]["cell_merges"] == merges
    table = rf.table_by_id(rf.result_tables(job_id), TID)
    assert table["cell_merges"] == merges
    assert table["cell_merges_explicit"] is True
    assert table["rows"] == JOINED


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_join_rows_and_delete_reflected_in_source_rows(store, job_id):
    rf.continue_(job_id)
    original_len = len(rf.default_table()["rows"])
    _rev_patch(job_id, {"rows": JOINED}, base_rev=0, seq=1)
    row = store.row(job_id, TID)
    assert len(row.source_rows) == original_len - 1
    labels = [r[0] for r in row.source_rows]
    assert "Machinery & Transport" in labels
    assert "Machinery &" not in labels and "Transport" not in labels


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_identical_patch_twice_is_idempotent(store, job_id):
    rf.continue_(job_id)
    _rev_patch(job_id, {"rows": JOINED}, base_rev=0, seq=1)
    reviews_once = copy.deepcopy(store.reviews(job_id))
    row_once = copy.deepcopy(store.row(job_id, TID))
    status, body = _rev_patch(job_id, {"rows": JOINED}, base_rev=1, seq=2)
    assert status == 200 and body["changed"] is False and body["review_rev"] == 1
    after = store.reviews(job_id)
    assert {k: v for k, v in after[TID].items() if k != "_ordering"} == {
        k: v for k, v in reviews_once[TID].items() if k != "_ordering"
    }
    assert store.row(job_id, TID).write_count == row_once.write_count
    assert len([k for k in store.tables if k[0] == job_id]) == 1


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_continue_twice_same_body_is_noop(store, job_id):
    overlay = [{"table_id": TID, "review_rev": 0, "rows": JOINED}]
    rf.continue_(job_id, overlay)
    row = copy.deepcopy(store.row(job_id, TID))
    rev = store.reviews(job_id)[TID]["review_rev"]
    out = rf.continue_(job_id, [{**overlay[0], "review_rev": rev}])
    assert out["stale_tables"] == []
    after = store.row(job_id, TID)
    assert after.write_count == row.write_count
    assert after.id == row.id
    assert after.deleted_at is None
    assert store.reviews(job_id)[TID]["review_rev"] == rev


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_continue_with_stale_rev_does_not_overwrite(store, job_id):
    _rev_patch(job_id, {"title": "Newest"}, base_rev=0, seq=1)
    out = rf.continue_(job_id, [{"table_id": TID, "review_rev": 0, "title": "Stale"}])
    assert out["stale_tables"] == [TID]
    assert store.reviews(job_id)[TID]["title"] == "Newest"
    assert store.row(job_id, TID).title == "Newest"


def test_untouched_table_is_unchanged(store, monkeypatch):
    jid = "job-two-tables"
    second = {
        "title": "Untouched",
        "columns": [{"name": "Sex"}, {"name": "Count"}],
        "rows": [["Male", "1"], ["Female", "2"]],
    }
    rf.register_job(store, rf.make_job(jid, tables=[rf.default_table(), second]))
    try:
        before = copy.deepcopy(rf.table_by_id(rf.result_tables(jid), "1-1"))
        rf.patch(
            jid, TID,
            {"rows": JOINED, "base_rev": 0, "edit_seq": 1, "client_instance_id": "x"},
            headers=rf.PROTOCOL_HEADERS,
        )
        rf.continue_(jid)
        after = rf.table_by_id(rf.result_tables(jid), "1-1")
        assert after["rows"] == before["rows"]
        assert after["title"] == before["title"]
        assert after["columns"] == before["columns"]
    finally:
        rf.forget_job(jid)


def _push_loader_tables(store, job_id):
    """Same steps as catalogue_publish._load_sources for a PDF job."""
    from app.services.ingestion.review_tables import compose_review_table

    reviews = store.get_job_reviews(None, job_id)
    return [
        compose_review_table(None, t, reviews.get(str(t.get("table_id") or "")))
        for t in store.list_active_tables(None, job_id)
    ]


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_push_composes_newer_review_over_stale_row(store, job_id):
    rf.continue_(job_id)
    store.fail_sync = True
    _rev_patch(job_id, {"rows": JOINED}, base_rev=0, seq=1)
    store.fail_sync = False
    assert store.row(job_id, TID).source_rows != JOINED
    pushed = rf.table_by_id(_push_loader_tables(store, job_id), TID)
    assert pushed["rows"] == JOINED
    labels = [r[0] for r in pushed["rows"]]
    assert "Machinery &" not in labels and "Transport" not in labels


@pytest.mark.parametrize("job_id", SOURCE_TYPES, indirect=True)
def test_push_composing_composed_row_is_noop(store, job_id):
    rf.continue_(job_id)
    _rev_patch(job_id, {"rows": JOINED, "title": "T"}, base_rev=0, seq=1)
    once = _push_loader_tables(store, job_id)
    from app.services.ingestion.review_tables import compose_review_table

    reviews = store.get_job_reviews(None, job_id)
    twice = [compose_review_table(None, t, reviews.get(str(t["table_id"]))) for t in once]
    assert twice == once
