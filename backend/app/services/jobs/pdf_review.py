"""PDF review → persist → grouping workflows (shared by HTTP routes)."""
from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.core.exceptions import AppError, NotFoundError
from app.db.repositories import pdf_jobs as pdf_jobs_repo
from app.db.session import session_scope
from app.services.credentials.service import LlmCredentials
from app.services.grouping import pdf_grouping
from app.services.jobs import review_store
from app.services.llm_client import llm_credentials_context
from app.workers.extraction_jobs import (
    _get_pdf_job,
    _pdf_jobs_lock,
    _pdf_tables_from_job,
    job_extraction_complete,
)


def persist_approved_and_group(
    *,
    job_id: str,
    user_email: str,
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    base_url: Optional[str] = None,
    model: Optional[str] = None,
    credentials: Optional[LlmCredentials] = None,
    tables_overlay: Optional[List[Dict[str, Any]]] = None,
    approved_table_ids: Optional[List[Any]] = None,
    protocol: Optional[str] = None,
) -> Dict[str, Any]:
    """Write approved Preview tables and propose/apply grouping.

    The Continue payload is folded into ``job["reviews"]`` per table only when
    its ``review_rev`` is current; a newer saved review always wins and stale
    tables are reported in ``stale_tables``. Tables are then composed with the
    shared precedence rule before they are written to ``pdf_tables``.
    """
    if credentials is not None:
        api_key = credentials.api_key
        provider = credentials.provider
        base_url = credentials.base_url
        model = credentials.model

    with _pdf_jobs_lock:
        job = _get_pdf_job(job_id)
        if not job or job.get("user_email") != user_email:
            raise NotFoundError("Job not found")
        if not job_extraction_complete(job.get("status")):
            raise AppError(
                f"Job not finished yet (status={job.get('status')})",
                status_code=409,
            )
        cached_copy = dict(job)

    stale_tables: List[str] = []
    if isinstance(tables_overlay, list) and tables_overlay:
        folded: Dict[str, Any] = {}

        def _fold(reviews: Dict[str, Any]) -> Dict[str, Any]:
            folded.update(
                review_store.fold_continue_overlay(
                    reviews, tables_overlay, protocol=protocol
                )
            )
            return {"write": bool(folded.get("changed_table_ids"))}

        review_store.commit_reviews_update(job_id, _fold, cached_job=cached_copy)
        stale_tables = list(folded.get("stale_tables") or [])

    with _pdf_jobs_lock:
        job = _get_pdf_job(job_id) or cached_copy
        tables = _pdf_tables_from_job(job)
        filename = job.get("filename")
        reviews_now = dict(job.get("reviews") or {})

        if isinstance(approved_table_ids, list) and approved_table_ids:
            allowed = {str(tid) for tid in approved_table_ids if tid}
            tables = [t for t in tables if str(t.get("table_id") or "") in allowed]
            if not tables:
                raise AppError("No approved tables matched this job", status_code=400)

        if not tables:
            raise AppError(
                "No tables were extracted — upload another file or try again",
                status_code=400,
            )

    cache_revs = {
        str(t.get("table_id")): review_store.current_rev(reviews_now.get(str(t.get("table_id"))))
        for t in tables
        if isinstance(reviews_now.get(str(t.get("table_id") or "")), dict)
    }
    key = (api_key or "").strip() or None
    with session_scope() as session:
        persisted = pdf_jobs_repo.persist_approved_tables(
            session,
            job_id=job_id,
            user_email=user_email,
            filename=filename,
            tables=tables,
            cache_revs=cache_revs,
        )
        with llm_credentials_context(
            key,
            provider=provider,
            base_url=base_url,
            model=model,
        ):
            proposal = pdf_grouping.propose_groups(
                session, job_id, api_key=key, reindex=False
            )
        grouping = pdf_grouping.apply_proposal_to_db(session, job_id, proposal)
    _clear_cache_stale(job_id, list(cache_revs))
    return {
        "ok": True,
        "job_id": job_id,
        "table_count": len(persisted),
        "grouping": grouping,
        "stale_tables": stale_tables,
    }


def _clear_cache_stale(job_id: str, table_ids: List[str]) -> None:
    """Continue rewrote the cache from the composed tables; drop stale flags."""
    if not table_ids:
        return

    def _clear(reviews: Dict[str, Any]) -> Dict[str, Any]:
        changed = False
        for tid in table_ids:
            review = reviews.get(tid)
            if isinstance(review, dict) and review.get("cache_stale"):
                reviews[tid] = {k: v for k, v in review.items() if k != "cache_stale"}
                changed = True
        return {"write": changed}

    try:
        review_store.commit_reviews_update(job_id, _clear)
    except Exception:
        pass
