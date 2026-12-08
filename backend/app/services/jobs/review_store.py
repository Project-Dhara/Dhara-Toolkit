"""Revisioned review writes: one authoritative rule for PATCH and Continue.

``job["reviews"][table_id]`` is the authoritative record of steward edits.
Content (overlay keys + ``review_rev`` + ``review_updated_at``) changes only
when the overlay actually changes. Per-tab request ordering lives separately in
``reviews[tid]["_ordering"]`` so a no-op save still records its ``edit_seq``.
Timestamps are never used for ordering; the server revision is the authority.
"""
from __future__ import annotations

import copy
import logging
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from app.services.ingestion.review_tables import (
    review_overlay_content,
    sanitize_review_overlay,
)

logger = logging.getLogger(__name__)

PROTOCOL_HEADER = "X-Dhara-Review-Protocol"
PROTOCOL_VERSION = "2"
REVISION_FIELDS = ("base_rev", "client_instance_id", "edit_seq")
LOCK_TIMEOUT_MS = 5000


class ReviewProtocolError(Exception):
    """A revision rule refused the request (maps to 400 / 409)."""

    def __init__(self, status_code: int, code: str, message: str, **extra: Any):
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.extra = extra

    def body(self) -> Dict[str, Any]:
        return {"detail": self.message, "code": self.code, **self.extra}


class ReviewStoreUnavailable(Exception):
    """The job row lock could not be taken in time (retryable)."""


@dataclass
class ReviewOutcome:
    write: bool
    response: Dict[str, Any]
    changed_table_ids: List[str] = field(default_factory=list)


def _int_or_none(value: Any) -> Optional[int]:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, str) and value.strip().lstrip("-").isdigit():
        return int(value.strip())
    return None


def current_rev(review: Any) -> int:
    if not isinstance(review, dict):
        return 0
    return _int_or_none(review.get("review_rev")) or 0


def is_revisioned_request(payload: Dict[str, Any], protocol: Optional[str]) -> bool:
    if str(protocol or "").strip() == PROTOCOL_VERSION:
        return True
    return any(k in payload for k in REVISION_FIELDS)


def _merge_overlay(existing: Dict[str, Any], overlay: Dict[str, Any], now: float) -> bool:
    """Fold ``overlay`` into ``existing`` in place; bump rev only on real change."""
    before = review_overlay_content(existing)
    after = {**before, **overlay}
    if after == before:
        return False
    existing.update(overlay)
    existing["review_rev"] = current_rev(existing) + 1
    existing["review_updated_at"] = now
    return True


def apply_review_patch(
    reviews: Dict[str, Any],
    table_id: str,
    payload: Dict[str, Any],
    *,
    protocol: Optional[str] = None,
    now: Optional[float] = None,
) -> ReviewOutcome:
    """Apply one PATCH to ``reviews`` (mutated in place). Pure aside from that.

    Raises ``ReviewProtocolError`` for 400 / 409 outcomes.
    """
    now = time.time() if now is None else now
    payload = payload if isinstance(payload, dict) else {}
    existing = reviews.get(table_id)
    existing = dict(existing) if isinstance(existing, dict) else {}
    rev = current_rev(existing)
    overlay = sanitize_review_overlay(payload)

    if not is_revisioned_request(payload, protocol):
        if existing.get("rev_protected"):
            raise ReviewProtocolError(
                409,
                "revision_required",
                "This table was updated elsewhere, reload to continue",
                review_rev=rev,
            )
        changed = _merge_overlay(existing, overlay, now)
        if changed:
            reviews[table_id] = existing
        return ReviewOutcome(
            write=changed,
            response={
                "ok": True,
                "applied": True,
                "changed": changed,
                "review_rev": current_rev(existing),
            },
            changed_table_ids=[table_id] if changed else [],
        )

    base_rev = _int_or_none(payload.get("base_rev"))
    edit_seq = _int_or_none(payload.get("edit_seq"))
    client_id = str(payload.get("client_instance_id") or "").strip()
    if base_rev is None or edit_seq is None or not client_id:
        raise ReviewProtocolError(
            400,
            "revision_fields_missing",
            "base_rev, client_instance_id and edit_seq are required",
        )

    ordering = existing.get("_ordering") if isinstance(existing.get("_ordering"), dict) else {}
    seqs = dict(ordering.get("seqs") or {})
    last_seq = _int_or_none(seqs.get(client_id))
    if last_seq is not None and edit_seq <= last_seq:
        return ReviewOutcome(
            write=False,
            response={
                "ok": True,
                "applied": False,
                "changed": False,
                "reason": "duplicate" if edit_seq == last_seq else "superseded",
                "review_rev": rev,
            },
        )

    if base_rev != rev:
        raise ReviewProtocolError(
            409,
            "revision_conflict",
            "This table was saved elsewhere since you opened it",
            review_rev=rev,
            review=review_overlay_content(existing),
        )

    changed = _merge_overlay(existing, overlay, now)
    seqs[client_id] = edit_seq
    new_ordering = {**ordering, "seqs": seqs}
    if changed:
        new_ordering["last_writer"] = client_id
    existing["_ordering"] = new_ordering
    existing["rev_protected"] = True
    reviews[table_id] = existing
    return ReviewOutcome(
        write=True,
        response={
            "ok": True,
            "applied": True,
            "changed": changed,
            "review_rev": current_rev(existing),
        },
        changed_table_ids=[table_id] if changed else [],
    )


def fold_continue_overlay(
    reviews: Dict[str, Any],
    tables_overlay: Optional[List[Dict[str, Any]]],
    *,
    protocol: Optional[str] = None,
    now: Optional[float] = None,
) -> Dict[str, Any]:
    """Fold Continue payload tables into ``reviews`` (mutated in place).

    A table's payload is folded only when its ``review_rev`` is current (or, for
    revisionless legacy payloads, when the table is not ``rev_protected``).
    Stale payloads are ignored and reported. Continue carries no ``edit_seq``,
    so a no-op fold writes nothing at all.
    """
    now = time.time() if now is None else now
    revisioned_protocol = str(protocol or "").strip() == PROTOCOL_VERSION
    stale: List[str] = []
    changed_ids: List[str] = []
    for t in tables_overlay or []:
        if not isinstance(t, dict) or not t.get("table_id"):
            continue
        tid = str(t["table_id"])
        existing = reviews.get(tid)
        existing = dict(existing) if isinstance(existing, dict) else {}
        rev = current_rev(existing)
        payload_rev = _int_or_none(t.get("review_rev"))
        if payload_rev is None:
            if existing.get("rev_protected"):
                stale.append(tid)
                continue
        elif payload_rev != rev and tid in reviews:
            stale.append(tid)
            continue
        overlay = sanitize_review_overlay(t)
        changed = _merge_overlay(existing, overlay, now)
        if changed:
            if payload_rev is not None or revisioned_protocol:
                existing["rev_protected"] = True
            reviews[tid] = existing
            changed_ids.append(tid)
    return {"stale_tables": stale, "changed_table_ids": changed_ids}


# --- persistence -------------------------------------------------------------


def _swap_cached_reviews(job_id: str, reviews: Dict[str, Any]) -> None:
    from app.workers.extraction_jobs import _pdf_jobs, _pdf_jobs_lock

    with _pdf_jobs_lock:
        cached = _pdf_jobs.get(job_id)
        if cached is not None:
            cached["reviews"] = copy.deepcopy(reviews)


def _is_lock_timeout(exc: Exception) -> bool:
    text = str(getattr(exc, "orig", exc) or exc).lower()
    return "lock timeout" in text or "locknotavailable" in text


def commit_reviews_update(
    job_id: str,
    mutate_fn: Callable[[Dict[str, Any]], Any],
    *,
    cached_job: Optional[Dict[str, Any]] = None,
) -> Any:
    """Strict, row-locked review write.

    One transaction: ``SELECT … FOR UPDATE`` the ``pdf_jobs`` row, mutate a deep
    copy of the committed reviews, write, commit. Only after the commit is the
    in-memory cache swapped. Any failure rolls back and leaves the cache alone.
    ``mutate_fn`` returns either a ``ReviewOutcome`` or an object with a truthy
    ``write`` attribute / key.
    """
    from app.db.repositories import pdf_jobs as repo
    from app.db.session import session_scope

    new_reviews: Dict[str, Any] = {}
    try:
        with session_scope() as session:
            repo.set_review_lock_timeout(session, LOCK_TIMEOUT_MS)
            row = repo.lock_job_row(session, job_id)
            if row is None and cached_job is not None:
                repo.save_working_job(session, cached_job)
                row = repo.lock_job_row(session, job_id)
            if row is None:
                from app.core.exceptions import NotFoundError

                raise NotFoundError("Job not found")
            committed = row.reviews if isinstance(row.reviews, dict) else {}
            new_reviews = copy.deepcopy(committed)
            outcome = mutate_fn(new_reviews)
            write = getattr(outcome, "write", None)
            if write is None and isinstance(outcome, dict):
                write = outcome.get("write")
            if write:
                repo.store_job_reviews(row, new_reviews)
                session.flush()
            else:
                new_reviews = copy.deepcopy(committed)
    except ReviewProtocolError:
        raise
    except Exception as exc:
        if _is_lock_timeout(exc):
            raise ReviewStoreUnavailable("Another save is in progress, retry") from exc
        raise
    _swap_cached_reviews(job_id, new_reviews)
    return outcome


def sync_cache_after_write(job_id: str, table_id: str, review_rev: int) -> bool:
    """Best-effort ``pdf_tables`` write-through after a committed review.

    Returns ``cache_synced``. On failure logs ``review_cache_write_failed`` and
    marks ``cache_stale`` on the review; readers still compose from reviews.
    """
    from app.db.repositories import pdf_jobs as repo
    from app.db.session import session_scope

    try:
        with session_scope() as session:
            repo.set_review_lock_timeout(session, LOCK_TIMEOUT_MS)
            result = repo.sync_table_cache(session, job_id, table_id)
        if result.get("synced"):
            _refresh_cached_review_flags(job_id, table_id)
            return True
        return False
    except Exception as exc:
        logger.warning(
            "event=review_cache_write_failed job_id=%s table_id=%s review_rev=%s error=%s",
            job_id,
            table_id,
            review_rev,
            exc,
        )
        try:
            def _mark(reviews: Dict[str, Any]) -> Dict[str, Any]:
                review = reviews.get(table_id)
                if not isinstance(review, dict) or review.get("cache_stale"):
                    return {"write": False}
                reviews[table_id] = {**review, "cache_stale": True}
                return {"write": True}

            commit_reviews_update(job_id, _mark)
        except Exception as mark_exc:
            logger.warning(
                "could not flag cache_stale for %s/%s: %s", job_id, table_id, mark_exc
            )
        return False


def _refresh_cached_review_flags(job_id: str, table_id: str) -> None:
    """Drop a ``cache_stale`` flag the sync cleared from the process cache."""
    from app.workers.extraction_jobs import _pdf_jobs, _pdf_jobs_lock

    with _pdf_jobs_lock:
        cached = _pdf_jobs.get(job_id)
        review = ((cached or {}).get("reviews") or {}).get(table_id)
        if isinstance(review, dict) and review.get("cache_stale"):
            review.pop("cache_stale", None)
