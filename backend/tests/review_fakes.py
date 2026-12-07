"""In-memory, row-locked stand-in for ``pdf_jobs`` / ``pdf_tables``.

The real review store, PATCH route handler, Continue service and compose rules
run unchanged; only the database layer is replaced. Each fake session takes a
per-job lock (like ``SELECT … FOR UPDATE``), stages its writes, and applies
them on commit — or drops them when the commit fails.
"""
from __future__ import annotations

import asyncio
import contextlib
import copy
import json
import threading
import uuid
from collections import defaultdict
from types import SimpleNamespace
from typing import Any, Callable, Dict, Optional

from app.db.repositories import pdf_jobs as repo
from app.services.ingestion.review_tables import compose_review_table

USER = "steward@example.com"


class FakeSession:
    def __init__(self, store: "FakeStore"):
        self.store = store
        self.held: set = set()
        self.reviews: Dict[str, dict] = {}
        self.rows: Dict[tuple, SimpleNamespace] = {}

    def lock(self, job_id: str) -> None:
        if job_id in self.held:
            return
        self.store.locks[job_id].acquire()
        self.held.add(job_id)

    def row(self, key: tuple) -> Optional[SimpleNamespace]:
        if key in self.rows:
            return self.rows[key]
        stored = self.store.tables.get(key)
        if stored is None:
            return None
        self.rows[key] = copy.deepcopy(stored)
        return self.rows[key]

    def commit(self) -> None:
        if self.store.fail_commit:
            raise RuntimeError("simulated commit failure")
        for job_id, reviews in self.reviews.items():
            self.store.jobs[job_id]["reviews"] = copy.deepcopy(reviews)
            self.store.review_commits += 1
        for key, row in self.rows.items():
            self.store.tables[key] = copy.deepcopy(row)

    def release(self) -> None:
        for job_id in list(self.held):
            self.store.locks[job_id].release()
        self.held.clear()

    # SQLAlchemy-ish no-ops used by repo helpers.
    def flush(self) -> None:
        return None


class FakeJobRow:
    def __init__(self, session: FakeSession, job_id: str, reviews: dict):
        self._session = session
        self.job_id = job_id
        self.reviews = reviews


class FakeStore:
    def __init__(self) -> None:
        self.jobs: Dict[str, dict] = {}
        self.tables: Dict[tuple, SimpleNamespace] = {}
        self.locks: Dict[str, threading.Lock] = defaultdict(threading.Lock)
        self.fail_commit = False
        self.fail_sync = False
        self.before_sync: Optional[Callable[[str], None]] = None
        self.review_commits = 0
        self.grouping_calls = 0

    # --- session ---------------------------------------------------------
    @contextlib.contextmanager
    def session_scope(self):
        session = FakeSession(self)
        try:
            yield session
            session.commit()
        finally:
            session.release()

    # --- repo replacements ---------------------------------------------
    def lock_job_row(self, session: FakeSession, job_id: str):
        if job_id not in self.jobs:
            return None
        session.lock(job_id)
        if job_id not in session.reviews:
            session.reviews[job_id] = copy.deepcopy(self.jobs[job_id].get("reviews") or {})
        return FakeJobRow(session, job_id, session.reviews[job_id])

    def store_job_reviews(self, row: FakeJobRow, reviews: dict) -> None:
        row.reviews = reviews
        row._session.reviews[row.job_id] = reviews

    def save_working_job(self, session: FakeSession, job: dict) -> None:
        jid = job["job_id"]
        if jid not in self.jobs:
            self.jobs[jid] = {"reviews": copy.deepcopy(job.get("reviews") or {})}

    def get_job_reviews(self, session: FakeSession, job_id: str) -> dict:
        return copy.deepcopy((self.jobs.get(job_id) or {}).get("reviews") or {})

    def list_active_tables(self, session: FakeSession, job_id: str) -> list:
        rows = [
            r for (jid, _), r in self.tables.items()
            if jid == job_id and r.deleted_at is None
        ]
        rows.sort(key=lambda r: (r.page is None, r.page or 0, r.table_id))
        return [repo._row_to_table(r) for r in rows]

    def persist_approved_tables(
        self, session, *, job_id, user_email, filename, tables, cache_revs=None
    ) -> list:
        kept = set()
        out = []
        for t in tables:
            tid = str(t.get("table_id") or "")
            if not tid:
                continue
            values = repo._table_row_values(t)
            rev = (cache_revs or {}).get(tid)
            key = (job_id, tid)
            row = session.row(key)
            if row is None:
                row = _new_row(job_id, tid)
                session.rows[key] = row
            elif not repo.cache_write_needed(
                active=row.deleted_at is None,
                row_matches=repo._row_matches_values(row, values),
                cache_rev=repo._cache_rev_value(row),
                rev=rev,
            ):
                kept.add(key)
                out.append(repo._row_to_table(row))
                continue
            for k, v in values.items():
                setattr(row, k, copy.deepcopy(v))
            if rev is not None:
                row.cache_rev = rev
            row.deleted_at = None
            row.write_count += 1
            kept.add(key)
            out.append(repo._row_to_table(row))
        for key in list(self.tables):
            if key[0] == job_id and key not in kept:
                row = session.row(key)
                if row.deleted_at is None:
                    row.deleted_at = "deleted"
        return out

    def sync_table_cache(self, session: FakeSession, job_id: str, table_id: str) -> dict:
        if self.before_sync is not None:
            self.before_sync(table_id)
        if self.fail_sync:
            raise RuntimeError("simulated cache write failure")
        job = self.lock_job_row(session, job_id)
        if job is None:
            return {"synced": False, "reason": "job_missing"}
        review = job.reviews.get(table_id)
        if not isinstance(review, dict):
            return {"synced": True, "reason": "no_review"}
        rev = review.get("review_rev") if isinstance(review.get("review_rev"), int) else 0
        row = session.row((job_id, table_id))
        if row is None or row.deleted_at is not None:
            return {"synced": True, "reason": "no_row", "review_rev": rev}
        cache_rev = repo._cache_rev_value(row)
        if rev > cache_rev:
            composed = compose_review_table(None, repo._row_to_table(row), review)
            values = repo._table_row_values(composed)
            values.pop("page", None)
            for k, v in values.items():
                setattr(row, k, copy.deepcopy(v))
            row.cache_rev = rev
            row.write_count += 1
            cache_rev = rev
        if review.get("cache_stale") and cache_rev >= rev:
            new_reviews = dict(job.reviews)
            cleared = dict(review)
            cleared.pop("cache_stale", None)
            new_reviews[table_id] = cleared
            self.store_job_reviews(job, new_reviews)
        return {"synced": True, "review_rev": rev, "cache_rev": cache_rev}

    # --- helpers ----------------------------------------------------------
    def row(self, job_id: str, table_id: str) -> SimpleNamespace:
        return self.tables[(job_id, table_id)]

    def reviews(self, job_id: str) -> dict:
        return self.jobs[job_id]["reviews"]


def _new_row(job_id: str, table_id: str) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        job_id=job_id,
        table_id=table_id,
        page=None,
        title=None,
        columns=[],
        source_rows=[],
        classification={},
        human_review_needed=False,
        human_review_reason=None,
        semantic_status=None,
        deleted_at=None,
        cache_rev=None,
        write_count=0,
    )


def install(monkeypatch, store: FakeStore) -> FakeStore:
    """Route the review store, Continue and readers to ``store``."""
    import app.db.session as db_session
    from app.services.grouping import pdf_grouping
    from app.services.jobs import pdf_review
    from app.workers import extraction_jobs

    monkeypatch.setattr(db_session, "session_scope", store.session_scope)
    monkeypatch.setattr(extraction_jobs, "session_scope", store.session_scope)
    monkeypatch.setattr(pdf_review, "session_scope", store.session_scope)
    from app.services.ingestion import table_ids

    monkeypatch.setattr(extraction_jobs, "_save_pdf_job", lambda job: None)
    # Dataset-id allocation queries the catalogue; ids are not under test here.
    monkeypatch.setattr(table_ids, "ensure_sequential_dataset_ids_on_job", lambda job: False)
    monkeypatch.setattr(repo, "set_review_lock_timeout", lambda session, ms: None)
    monkeypatch.setattr(repo, "lock_job_row", store.lock_job_row)
    monkeypatch.setattr(repo, "store_job_reviews", store.store_job_reviews)
    monkeypatch.setattr(repo, "save_working_job", store.save_working_job)
    monkeypatch.setattr(repo, "get_job_reviews", store.get_job_reviews)
    monkeypatch.setattr(repo, "list_active_tables", store.list_active_tables)
    monkeypatch.setattr(repo, "persist_approved_tables", store.persist_approved_tables)
    monkeypatch.setattr(repo, "sync_table_cache", store.sync_table_cache)

    def _grouping(*_a, **_k):
        store.grouping_calls += 1
        return {"groups": []}

    monkeypatch.setattr(pdf_grouping, "propose_groups", _grouping)
    monkeypatch.setattr(pdf_grouping, "apply_proposal_to_db", lambda s, j, p: {"applied": True})
    return store


def make_job(job_id: str, *, source_type: str = "pdf", tables=None, reviews=None) -> dict:
    """A finished job whose result holds ``tables`` on page/sheet 1."""
    ext = {"pdf": "pdf", "excel": "xlsx", "xls": "xls", "csv": "csv"}[source_type]
    stype = "excel" if source_type in ("excel", "xls") else source_type
    result_tables = []
    for t in tables or [default_table()]:
        entry = {"source_type": stype, "page": 1, **copy.deepcopy(t)}
        if stype == "excel":
            entry.setdefault("sheet", "Sheet1")
        result_tables.append(entry)
    return {
        "job_id": job_id,
        "user_email": USER,
        "status": "done",
        "filename": f"fixture.{ext}",
        "source_type": stype,
        "result": {1: {"tables": result_tables}},
        "reviews": copy.deepcopy(reviews or {}),
        "deleted_table_ids": [],
    }


def default_table() -> dict:
    return {
        "title": "Industries by units",
        "columns": [{"name": "Description"}, {"name": "Units"}, {"name": "Workers"}],
        "rows": [
            ["Metal products", "10", "120"],
            ["Machinery &", "4", "50"],
            ["Transport", "", ""],
            ["Food products", "7", "80"],
        ],
    }


def register_job(store: FakeStore, job: dict) -> str:
    """Put ``job`` in the process cache and the fake durable store."""
    from app.workers.extraction_jobs import _pdf_jobs, _pdf_jobs_lock

    with _pdf_jobs_lock:
        _pdf_jobs[job["job_id"]] = job
    store.jobs[job["job_id"]] = {"reviews": copy.deepcopy(job.get("reviews") or {})}
    return job["job_id"]


def forget_job(job_id: str) -> None:
    from app.workers.extraction_jobs import _pdf_jobs, _pdf_jobs_lock

    with _pdf_jobs_lock:
        _pdf_jobs.pop(job_id, None)


class FakeRequest:
    def __init__(self, headers: Optional[dict] = None):
        self.headers = {k: v for k, v in (headers or {}).items()}


PROTOCOL_HEADERS = {"X-Dhara-Review-Protocol": "2"}


def patch(job_id: str, table_id: str, payload: dict, *, headers=None) -> tuple[int, dict]:
    """Call the real PATCH route handler; returns ``(status_code, body)``."""
    from fastapi import HTTPException
    from fastapi.responses import JSONResponse

    from app.api.routes.pdf import pdf_review_table
    from app.schemas.pdf import ReviewTablePatch

    try:
        resp = asyncio.run(
            pdf_review_table(
                job_id,
                table_id,
                ReviewTablePatch(**payload),
                FakeRequest(headers),
                user_email=USER,
            )
        )
    except HTTPException as e:
        return e.status_code, {"detail": e.detail}
    if isinstance(resp, JSONResponse):
        return resp.status_code, json.loads(resp.body)
    return 200, resp


def result_tables(job_id: str) -> list:
    """What ``/result`` returns for the job (real reader path)."""
    from app.workers.extraction_jobs import _get_pdf_job, _pdf_jobs_lock, _pdf_tables_from_job

    with _pdf_jobs_lock:
        job = _get_pdf_job(job_id)
        return _pdf_tables_from_job(job)


def continue_(job_id: str, tables_overlay=None, *, protocol: Optional[str] = "2", approved=None) -> dict:
    from app.services.jobs.pdf_review import persist_approved_and_group

    return persist_approved_and_group(
        job_id=job_id,
        user_email=USER,
        tables_overlay=tables_overlay,
        approved_table_ids=approved,
        protocol=protocol,
    )


def table_by_id(tables: list, table_id: str) -> dict:
    for t in tables:
        if str(t.get("table_id")) == str(table_id):
            return t
    raise AssertionError(f"table {table_id} not found")
