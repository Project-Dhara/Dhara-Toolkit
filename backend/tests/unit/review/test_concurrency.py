"""Concurrent save protection (A.5) against the real route handler + review store.

A fake row-locked store stands in for Postgres (``review_fakes``); latches force
arrival order. Starting ``review_rev`` is 5 for every scenario.
"""
from __future__ import annotations

import copy
import logging
import threading
import time

import pytest

from tests.support import review_fakes as rf

TID = "1-0"
JID = "job-concurrency"


@pytest.fixture
def store(monkeypatch):
    s = rf.install(monkeypatch, rf.FakeStore())
    job = rf.make_job(JID, reviews={TID: {"title": "Original", "review_rev": 5}})
    rf.register_job(s, job)
    # pdf_tables row at cache_rev 5 (Continue composed from rev 5).
    rf.continue_(JID)
    assert s.row(JID, TID).cache_rev == 5
    yield s
    rf.forget_job(JID)


def send(payload, *, base_rev, seq, cid, headers=rf.PROTOCOL_HEADERS):
    body = dict(payload)
    if base_rev is not None:
        body["base_rev"] = base_rev
    if seq is not None:
        body["edit_seq"] = seq
    if cid is not None:
        body["client_instance_id"] = cid
    return rf.patch(JID, TID, body, headers=headers)


def review(store):
    return store.reviews(JID)[TID]


def wait_until(pred, timeout=5.0):
    end = time.time() + timeout
    while time.time() < end:
        if pred():
            return True
        time.sleep(0.01)
    raise AssertionError("condition not reached")


def composed_title():
    return rf.table_by_id(rf.result_tables(JID), TID)["title"]


def test_same_tab_out_of_order(store):
    # B (seq 2) commits first; A (seq 1) arrives afterwards.
    status_b, b = send({"title": "B"}, base_rev=5, seq=2, cid="X")
    status_a, a = send({"title": "A"}, base_rev=5, seq=1, cid="X")
    assert status_b == 200 and b["applied"] is True and b["review_rev"] == 6
    assert status_a == 200 and a["applied"] is False and a["reason"] == "superseded"
    assert review(store)["title"] == "B"
    assert review(store)["review_rev"] == 6
    assert review(store)["_ordering"]["seqs"]["X"] == 2
    assert store.row(JID, TID).title == "B"
    assert composed_title() == "B"
    out = rf.continue_(JID, [{"table_id": TID, "review_rev": 6, "title": "B"}])
    assert out["stale_tables"] == []
    assert store.row(JID, TID).title == "B"


def test_cross_tab_first_commit_wins(store):
    _, x = send({"title": "B"}, base_rev=5, seq=1, cid="X")
    status, y = send({"title": "A"}, base_rev=5, seq=1, cid="Y")
    assert x["review_rev"] == 6
    assert status == 409 and y["code"] == "revision_conflict"
    assert y["review_rev"] == 6 and y["review"]["title"] == "B"
    assert review(store)["title"] == "B" and review(store)["review_rev"] == 6


def test_timestamps_and_large_seq_do_not_decide(store):
    send({"title": "B"}, base_rev=5, seq=1, cid="X")
    status, y = send({"title": "A", "client_time": 9e12}, base_rev=5, seq=999, cid="Y")
    assert status == 409 and y["code"] == "revision_conflict"
    assert review(store)["title"] == "B"


def test_merged_resend_after_conflict(store):
    send({"title": "B"}, base_rev=5, seq=1, cid="X")
    send({"title": "A"}, base_rev=5, seq=1, cid="Y")
    status, y = send({"title": "B", "rows": [["merged"]]}, base_rev=6, seq=2, cid="Y")
    assert status == 200 and y["review_rev"] == 7
    ordering = review(store)["_ordering"]
    assert ordering["last_writer"] == "Y"
    assert ordering["seqs"]["X"] == 1


def test_duplicate_retry_bumps_once(store):
    send({"title": "B"}, base_rev=5, seq=1, cid="X")
    status, again = send({"title": "B"}, base_rev=5, seq=1, cid="X")
    assert status == 200 and again["applied"] is False and again["reason"] == "duplicate"
    assert review(store)["review_rev"] == 6


def test_noop_still_records_ordering_exact_scenario(store):
    before = copy.deepcopy(review(store))
    row_writes = store.row(JID, TID).write_count
    # B: identical overlay to the stored review, arrives first.
    status_b, b = send({"title": "Original"}, base_rev=5, seq=2, cid="X")
    assert status_b == 200 and b["applied"] is True and b["changed"] is False
    assert review(store)["review_rev"] == 5
    assert review(store).get("review_updated_at") == before.get("review_updated_at")
    assert review(store)["_ordering"]["seqs"]["X"] == 2
    # A: older seq with a real change → superseded, nothing changes.
    status_a, a = send({"title": "A"}, base_rev=5, seq=1, cid="X")
    assert a["applied"] is False and a["reason"] == "superseded"
    assert review(store)["title"] == "Original" and review(store)["review_rev"] == 5
    assert store.row(JID, TID).write_count == row_writes
    _, again = send({"title": "Original"}, base_rev=5, seq=2, cid="X")
    assert again["reason"] == "duplicate"


def _latched_sync(store, *, fail_second=False):
    """First sync call (PATCH A) waits on ``release``; optional failure for B."""
    release = threading.Event()
    calls = {"n": 0}
    lock = threading.Lock()

    def hook(_tid):
        with lock:
            calls["n"] += 1
            n = calls["n"]
        if n == 1:
            assert release.wait(5)
        elif n == 2 and fail_second:
            raise RuntimeError("simulated cache write failure")

    store.before_sync = hook
    return release


def test_delayed_cache_write_cannot_regress(store):
    release = _latched_sync(store)
    results = {}
    t = threading.Thread(target=lambda: results.setdefault("a", send({"title": "A"}, base_rev=5, seq=1, cid="X")))
    t.start()
    wait_until(lambda: review(store)["review_rev"] == 6)
    _, b = send({"title": "B"}, base_rev=6, seq=2, cid="X")
    assert b["review_rev"] == 7 and b["cache_synced"] is True
    assert store.row(JID, TID).cache_rev == 7
    release.set()
    t.join(5)
    assert results["a"][0] == 200
    row = store.row(JID, TID)
    assert row.title == "B" and row.cache_rev == 7
    assert not review(store).get("cache_stale")
    assert composed_title() == "B"
    out = rf.continue_(JID, [{"table_id": TID, "review_rev": 7, "title": "B"}])
    assert out["stale_tables"] == []
    assert store.row(JID, TID).title == "B"


def test_delayed_write_after_failed_sync_repairs_cache(store):
    release = _latched_sync(store, fail_second=True)
    results = {}
    t = threading.Thread(target=lambda: results.setdefault("a", send({"title": "A"}, base_rev=5, seq=1, cid="X")))
    t.start()
    wait_until(lambda: review(store)["review_rev"] == 6)
    _, b = send({"title": "B"}, base_rev=6, seq=2, cid="X")
    assert b["cache_synced"] is False
    assert review(store).get("cache_stale") is True
    release.set()
    t.join(5)
    row = store.row(JID, TID)
    assert row.title == "B" and row.cache_rev == 7
    assert not review(store).get("cache_stale")


def test_old_client_after_protected_write(store):
    send({"title": "B"}, base_rev=5, seq=1, cid="X")
    status, body = send({"title": "legacy"}, base_rev=None, seq=None, cid=None, headers=None)
    assert status == 409 and body["code"] == "revision_required"
    assert review(store)["title"] == "B"


def test_cache_failure_then_conflict_still_rejected(store):
    store.fail_sync = True
    _, b = send({"title": "B"}, base_rev=5, seq=1, cid="X")
    assert b["cache_synced"] is False
    store.fail_sync = False
    status, y = send({"title": "A"}, base_rev=5, seq=1, cid="Y")
    assert status == 409
    assert composed_title() == "B"


def test_row_lock_serialises_two_processes(store):
    """Two writers with separate caches: sequential revs, no lost update."""
    from app.workers.extraction_jobs import _pdf_jobs

    errors = []
    applied = []

    def writer(cid, n):
        for i in range(n):
            while True:
                rev = store.reviews(JID)[TID]["review_rev"]
                status, body = send({"title": f"{cid}-{i}"}, base_rev=rev, seq=i + 1, cid=cid)
                if status == 200 and body.get("applied"):
                    applied.append(body["review_rev"])
                    break
                if status != 409:
                    errors.append((status, body))
                    return

    threads = [threading.Thread(target=writer, args=(c, 5)) for c in ("P1", "P2")]
    for t in threads:
        t.start()
    for t in threads:
        t.join(20)
    assert not errors
    assert sorted(applied) == list(range(6, 16))
    assert store.reviews(JID)[TID]["review_rev"] == 15
    assert _pdf_jobs[JID]["reviews"][TID]["review_rev"] == 15


# --- Atomic persistence / edge semantics ----------------------------------

def test_commit_failure_returns_error_and_keeps_cache(store):
    from app.workers.extraction_jobs import _pdf_jobs

    cached_before = copy.deepcopy(_pdf_jobs[JID]["reviews"])
    store.fail_commit = True
    status, _ = send({"title": "Lost"}, base_rev=5, seq=1, cid="X")
    store.fail_commit = False
    assert status >= 500
    assert _pdf_jobs[JID]["reviews"] == cached_before
    assert review(store)["title"] == "Original" and review(store)["review_rev"] == 5
    assert composed_title() == "Original"


def test_cache_write_failure_reported_and_healed_by_continue(store, caplog):
    store.fail_sync = True
    with caplog.at_level(logging.WARNING):
        status, body = send({"title": "Edited"}, base_rev=5, seq=1, cid="X")
    store.fail_sync = False
    assert status == 200 and body["ok"] is True and body["cache_synced"] is False
    assert any("event=review_cache_write_failed" in r.getMessage() for r in caplog.records)
    assert review(store)["cache_stale"] is True
    assert composed_title() == "Edited"
    rf.continue_(JID, [{"table_id": TID, "review_rev": 6, "title": "Edited"}])
    assert store.row(JID, TID).title == "Edited"
    assert not review(store).get("cache_stale")


# --- Legacy (revisionless) clients ------------------------------------------

@pytest.fixture
def legacy_store(monkeypatch):
    s = rf.install(monkeypatch, rf.FakeStore())
    rf.register_job(s, rf.make_job("job-legacy"))
    yield s
    rf.forget_job("job-legacy")


def test_legacy_patch_on_unprotected_table_applies(legacy_store):
    status, body = rf.patch("job-legacy", TID, {"title": "Legacy"})
    assert status == 200 and body["ok"] is True and body["review_rev"] == 1
    assert legacy_store.reviews("job-legacy")[TID]["title"] == "Legacy"


def test_protocol_header_without_fields_is_400(legacy_store):
    status, body = rf.patch("job-legacy", TID, {"title": "x"}, headers=rf.PROTOCOL_HEADERS)
    assert status == 400 and body["code"] == "revision_fields_missing"


def test_legacy_continue_folded_when_unprotected_and_ignored_when_protected(legacy_store):
    out = rf.continue_("job-legacy", [{"table_id": TID, "title": "Folded"}], protocol=None)
    assert out["stale_tables"] == []
    assert legacy_store.reviews("job-legacy")[TID]["title"] == "Folded"
    rf.patch(
        "job-legacy", TID,
        {"title": "Protected", "base_rev": 1, "edit_seq": 1, "client_instance_id": "X"},
        headers=rf.PROTOCOL_HEADERS,
    )
    out = rf.continue_("job-legacy", [{"table_id": TID, "title": "Old client"}], protocol=None)
    assert out["stale_tables"] == [TID]
    assert legacy_store.reviews("job-legacy")[TID]["title"] == "Protected"


def test_new_client_rev_before_legacy_write_is_stale(legacy_store):
    rf.patch("job-legacy", TID, {"title": "Legacy 1"})
    known_rev = legacy_store.reviews("job-legacy")[TID]["review_rev"]
    rf.patch("job-legacy", TID, {"title": "Legacy 2"})
    out = rf.continue_("job-legacy", [{"table_id": TID, "review_rev": known_rev, "title": "New"}])
    assert out["stale_tables"] == [TID]
    assert legacy_store.reviews("job-legacy")[TID]["title"] == "Legacy 2"


def test_continue_noop_rule(legacy_store):
    jid = "job-legacy"
    rf.continue_(jid, [{"table_id": TID, "review_rev": 0, "title": "Changed"}])
    rev = legacy_store.reviews(jid)[TID]["review_rev"]
    stamp = legacy_store.reviews(jid)[TID]["review_updated_at"]
    writes = legacy_store.row(jid, TID).write_count
    rf.continue_(jid, [{"table_id": TID, "review_rev": rev, "title": "Changed"}])
    assert legacy_store.reviews(jid)[TID]["review_rev"] == rev
    assert legacy_store.reviews(jid)[TID]["review_updated_at"] == stamp
    assert legacy_store.row(jid, TID).write_count == writes


def test_patch_before_continue_writes_no_table_row(legacy_store):
    status, body = rf.patch(
        "job-legacy", TID,
        {"title": "Early", "base_rev": 0, "edit_seq": 1, "client_instance_id": "X"},
        headers=rf.PROTOCOL_HEADERS,
    )
    assert status == 200 and body["cache_synced"] is True
    assert not legacy_store.tables
