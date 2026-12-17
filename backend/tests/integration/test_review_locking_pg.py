"""Row locking on real PostgreSQL (``SELECT … FOR UPDATE`` on ``pdf_jobs``).

Two worker processes (separate engines and separate in-memory job caches)
stand in for two API processes.
"""
from __future__ import annotations

import multiprocessing as mp
import os
import threading
import time
import uuid

import pytest
from sqlalchemy import text

pytestmark = pytest.mark.postgres

TID = "1-0"


def _job(job_id: str, user: str, *, title="Original", rev=5) -> dict:
    return {
        "job_id": job_id,
        "user_email": user,
        "status": "done",
        "filename": "fixture.pdf",
        "source_type": "pdf",
        "result": {
            "1": {
                "tables": [{
                    "title": "Industries",
                    "page": 1,
                    "source_type": "pdf",
                    "columns": [{"name": "Description"}, {"name": "Units"}],
                    "rows": [["Metal products", "10"], ["Machinery &", "4"], ["Transport", ""]],
                }]
            }
        },
        "reviews": {TID: {"title": title, "review_rev": rev}},
        "deleted_table_ids": [],
    }


def _seed(user: str, *, with_table=True) -> str:
    from app.db.repositories import pdf_jobs as repo
    from app.db.session import session_scope

    job_id = f"it-{uuid.uuid4().hex[:10]}"
    job = _job(job_id, user)
    with session_scope() as session:
        repo.save_working_job(session, job)
    if with_table:
        with session_scope() as session:
            repo.persist_approved_tables(
                session,
                job_id=job_id,
                user_email=user,
                filename="fixture.pdf",
                tables=[{
                    "table_id": TID,
                    "page": 1,
                    "title": "Original",
                    "columns": [{"name": "Description"}, {"name": "Units"}],
                    "rows": [["Metal products", "10"]],
                }],
                cache_revs={TID: 5},
            )
    return job_id


def _reviews(engine, job_id) -> dict:
    with engine.connect() as conn:
        value = conn.execute(text("SELECT reviews FROM pdf_jobs WHERE job_id = :j"), {"j": job_id}).scalar()
    return value or {}


def _table_row(engine, job_id) -> dict:
    with engine.connect() as conn:
        row = conn.execute(
            text(
                "SELECT title, cache_rev FROM pdf_tables "
                "WHERE job_id = :j AND table_id = :t AND deleted_at IS NULL"
            ),
            {"j": job_id, "t": TID},
        ).mappings().first()
    return dict(row) if row else {}


def _patch_fn(payload):
    from app.services.jobs.review_store import apply_review_patch

    return lambda reviews: apply_review_patch(reviews, TID, payload, protocol="2")


# --- worker processes ----------------------------------------------------------

def _holder(url, job_id, holding, release, out):
    os.environ["DATABASE_URL"] = url
    from app.services.jobs.review_store import apply_review_patch, commit_reviews_update

    def mutate(reviews):
        outcome = apply_review_patch(
            reviews, TID,
            {"title": "P1", "base_rev": 5, "edit_seq": 1, "client_instance_id": "P1"},
            protocol="2",
        )
        holding.set()
        release.wait(20)
        return outcome

    outcome = commit_reviews_update(job_id, mutate)
    out.put(("P1", outcome.response))


def _contender(url, job_id, out):
    os.environ["DATABASE_URL"] = url
    from app.services.jobs.review_store import (
        ReviewProtocolError,
        apply_review_patch,
        commit_reviews_update,
    )

    def attempt(base_rev, seq):
        return commit_reviews_update(
            job_id,
            lambda reviews: apply_review_patch(
                reviews, TID,
                {"title": "P2", "base_rev": base_rev, "edit_seq": seq, "client_instance_id": "P2"},
                protocol="2",
            ),
        )

    try:
        attempt(5, 1)
        out.put(("P2-first", "applied"))
    except ReviewProtocolError as e:
        out.put(("P2-first", e.code, e.extra.get("review_rev")))
        outcome = attempt(e.extra.get("review_rev"), 2)
        out.put(("P2-retry", outcome.response))


def test_row_lock_serialises_two_processes(pg_url, pg_engine, pg_user):
    job_id = _seed(pg_user)
    ctx = mp.get_context("spawn")
    holding, release, out = ctx.Event(), ctx.Event(), ctx.Queue()
    p1 = ctx.Process(target=_holder, args=(pg_url, job_id, holding, release, out))
    p1.start()
    assert holding.wait(30), "process 1 never took the lock"
    p2 = ctx.Process(target=_contender, args=(pg_url, job_id, out))
    p2.start()

    # Process 2 must be waiting on the pdf_jobs row lock.
    deadline = time.time() + 15
    waiting = False
    while time.time() < deadline and not waiting:
        with pg_engine.connect() as conn:
            waiting = bool(conn.execute(text(
                "SELECT 1 FROM pg_stat_activity "
                "WHERE wait_event_type = 'Lock' AND query ILIKE '%pdf_jobs%' AND query ILIKE '%FOR UPDATE%'"
            )).first())
        time.sleep(0.1)
    assert waiting, "second process was not blocked on the row lock"
    assert _reviews(pg_engine, job_id)[TID]["review_rev"] == 5

    release.set()
    p1.join(30)
    p2.join(30)
    results = {}
    while not out.empty():
        item = out.get()
        results[item[0]] = item[1:]
    assert results["P1"][0]["review_rev"] == 6
    assert results["P2-first"][:2] == ("revision_conflict", 6)
    assert results["P2-retry"][0]["review_rev"] == 7
    final = _reviews(pg_engine, job_id)[TID]
    assert final["review_rev"] == 7 and final["title"] == "P2"


def test_commit_failure_rolls_back(pg_engine, pg_user, monkeypatch):
    from tests.support import review_fakes as rf

    job_id = _seed(pg_user)
    with pg_engine.begin() as conn:
        conn.execute(text("""
            CREATE OR REPLACE FUNCTION it_fail_reviews() RETURNS trigger AS $$
            BEGIN
              IF NEW.reviews::text LIKE '%BOOM%' THEN
                RAISE EXCEPTION 'simulated commit failure';
              END IF;
              RETURN NEW;
            END $$ LANGUAGE plpgsql
        """))
        conn.execute(text("DROP TRIGGER IF EXISTS it_fail_reviews ON pdf_jobs"))
        conn.execute(text(
            "CREATE CONSTRAINT TRIGGER it_fail_reviews AFTER UPDATE ON pdf_jobs "
            "DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION it_fail_reviews()"
        ))
    job = _job(job_id, pg_user)
    from app.workers.extraction_jobs import _pdf_jobs, _pdf_jobs_lock

    with _pdf_jobs_lock:
        _pdf_jobs[job_id] = job
    monkeypatch.setattr(rf, "USER", pg_user)
    try:
        cached_before = dict(job["reviews"])
        status, _ = rf.patch(
            job_id, TID,
            {"title": "BOOM", "base_rev": 5, "edit_seq": 1, "client_instance_id": "X"},
            headers=rf.PROTOCOL_HEADERS,
        )
        assert status >= 500
        assert _reviews(pg_engine, job_id)[TID] == {"title": "Original", "review_rev": 5}
        assert _pdf_jobs[job_id]["reviews"] == cached_before
    finally:
        with pg_engine.begin() as conn:
            conn.execute(text("DROP TRIGGER IF EXISTS it_fail_reviews ON pdf_jobs"))
        rf.forget_job(job_id)


def test_delayed_cache_write_on_real_locks(pg_engine, pg_user, monkeypatch):
    from app.db.repositories import pdf_jobs as repo
    from app.services.jobs import review_store

    job_id = _seed(pg_user)
    original_sync = repo.sync_table_cache
    release = threading.Event()
    calls = {"n": 0}

    def latched(session, jid, tid):
        calls["n"] += 1
        if calls["n"] == 1:
            assert release.wait(20)
        return original_sync(session, jid, tid)

    monkeypatch.setattr(repo, "sync_table_cache", latched)

    review_store.commit_reviews_update(
        job_id, _patch_fn({"title": "A", "base_rev": 5, "edit_seq": 1, "client_instance_id": "X"})
    )
    t = threading.Thread(target=review_store.sync_cache_after_write, args=(job_id, TID, 6))
    t.start()
    review_store.commit_reviews_update(
        job_id, _patch_fn({"title": "B", "base_rev": 6, "edit_seq": 2, "client_instance_id": "X"})
    )
    assert review_store.sync_cache_after_write(job_id, TID, 7) is True
    assert _table_row(pg_engine, job_id) == {"title": "B", "cache_rev": 7}
    release.set()
    t.join(20)
    assert _table_row(pg_engine, job_id) == {"title": "B", "cache_rev": 7}
    assert not _reviews(pg_engine, job_id)[TID].get("cache_stale")


def test_noop_save_records_ordering_on_real_commit(pg_engine, pg_user):
    from app.services.jobs import review_store

    job_id = _seed(pg_user, with_table=False)
    outcome = review_store.commit_reviews_update(
        job_id,
        _patch_fn({"title": "Original", "base_rev": 5, "edit_seq": 2, "client_instance_id": "X"}),
    )
    assert outcome.response["changed"] is False
    stored = _reviews(pg_engine, job_id)[TID]
    assert stored["review_rev"] == 5 and stored["title"] == "Original"
    assert stored["_ordering"]["seqs"]["X"] == 2


def test_lock_scope_and_bounded_timeout(pg_engine, pg_user, monkeypatch):
    from app.db.repositories import pdf_jobs as repo
    from app.db.session import session_scope
    from app.services.jobs import review_store

    job_a = _seed(pg_user, with_table=False)
    job_b = _seed(pg_user, with_table=False)
    monkeypatch.setattr(review_store, "LOCK_TIMEOUT_MS", 300)
    holding, release = threading.Event(), threading.Event()

    def hold():
        with session_scope() as session:
            repo.lock_job_row(session, job_a)
            holding.set()
            release.wait(20)

    t = threading.Thread(target=hold)
    t.start()
    assert holding.wait(10)
    try:
        # A best-effort progress save on another job is not blocked.
        started = time.time()
        with session_scope() as session:
            repo.save_working_job(session, _job(job_b, pg_user, title="Progress"))
        assert time.time() - started < 2

        # A lock wait on the held job is bounded and maps to a retryable error.
        started = time.time()
        with pytest.raises(review_store.ReviewStoreUnavailable):
            review_store.commit_reviews_update(
                job_a, _patch_fn({"title": "X", "base_rev": 5, "edit_seq": 1, "client_instance_id": "Y"})
            )
        assert time.time() - started < 5
    finally:
        release.set()
        t.join(10)
