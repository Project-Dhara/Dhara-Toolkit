"""Coordinate Continue persist-and-group without blocking the API event loop.

One process runs one ``persist_approved_and_group`` at a time. Overlapping
empty-body requests for the same job join that run. A later Preview payload
waits for the earlier run, then applies its own tables. The guard is
process-local: desktop and Docker start a single uvicorn process.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Any, Dict, Optional

from app.services.jobs import pdf_review

_loop: asyncio.AbstractEventLoop | None = None
_lock: asyncio.Lock | None = None
_sem: asyncio.Semaphore | None = None
_slots: dict[str, "_Slot"] = {}


@dataclass
class _Slot:
    task: asyncio.Task
    empty_waiters: int = 0
    retry_claimed_for: Optional[asyncio.Task] = field(default=None)


def _ensure_loop_state() -> None:
    global _loop, _lock, _sem
    loop = asyncio.get_running_loop()
    if _loop is loop and _lock is not None and _sem is not None:
        return
    _loop = loop
    _lock = asyncio.Lock()
    _sem = asyncio.Semaphore(1)
    _slots.clear()


def _registry_lock() -> asyncio.Lock:
    _ensure_loop_state()
    assert _lock is not None
    return _lock


def _grouping_sem() -> asyncio.Semaphore:
    _ensure_loop_state()
    assert _sem is not None
    return _sem


def reset_persist_approved_gate() -> None:
    """Drop in-memory coordination state. Tests call this between cases."""
    global _loop, _lock, _sem
    _slots.clear()
    _loop = None
    _lock = None
    _sem = None


def registry_task(job_id: str) -> Optional[asyncio.Task]:
    slot = _slots.get(job_id)
    return None if slot is None else slot.task


def grouping_slots_held() -> int:
    """How many persist-and-group runs currently hold the process semaphore."""
    if _sem is None:
        return 0
    # Semaphore value is the remaining permits. Capacity is 1.
    return 1 - _sem._value  # noqa: SLF001 — test inspection of the live limit


def _failed(task: asyncio.Task) -> bool:
    if not task.done() or task.cancelled():
        return task.cancelled()
    return task.exception() is not None


def _consume_result(task: asyncio.Task) -> None:
    if task.cancelled():
        return
    try:
        task.exception()
    except (asyncio.CancelledError, asyncio.InvalidStateError):
        return


def _spawn(job_id: str, call_kwargs: Dict[str, Any], previous: Optional[asyncio.Task]) -> asyncio.Task:
    task = asyncio.create_task(
        _operate(call_kwargs, previous),
        name=f"persist-approved:{job_id}",
    )
    task.add_done_callback(lambda done, jid=job_id: _on_done(jid, done))
    return task


def _on_done(job_id: str, task: asyncio.Task) -> None:
    _consume_result(task)
    try:
        loop = task.get_loop()
    except RuntimeError:
        return
    if loop.is_closed():
        return
    loop.create_task(_cleanup_finished(job_id, task))


async def _cleanup_finished(job_id: str, task: asyncio.Task) -> None:
    async with _registry_lock():
        slot = _slots.get(job_id)
        if slot is None or slot.task is not task:
            return
        # Waiters still hold this job, including callers that have not yet
        # observed a failure and claimed the single retry.
        if slot.empty_waiters > 0:
            return
        _slots.pop(job_id, None)


async def _operate(
    call_kwargs: Dict[str, Any],
    previous: Optional[asyncio.Task],
) -> Dict[str, Any]:
    if previous is not None:
        try:
            await asyncio.shield(previous)
        except asyncio.CancelledError:
            raise
        except Exception:
            # A later payload still applies its own Preview edits after the
            # earlier run finishes, including when that earlier run failed.
            pass
    async with _grouping_sem():
        return await asyncio.to_thread(_invoke, call_kwargs)


def _invoke(call_kwargs: Dict[str, Any]) -> Dict[str, Any]:
    return pdf_review.persist_approved_and_group(**call_kwargs)


def _is_empty_body(
    tables_overlay: Optional[list],
    approved_table_ids: Optional[list],
) -> bool:
    return tables_overlay is None and approved_table_ids is None


async def _register(
    job_id: str,
    *,
    empty: bool,
    call_kwargs: Dict[str, Any],
) -> asyncio.Task:
    async with _registry_lock():
        slot = _slots.get(job_id)
        if empty and slot is not None and not slot.task.done():
            slot.empty_waiters += 1
            return slot.task
        if (
            empty
            and slot is not None
            and slot.task.done()
            and not _failed(slot.task)
            and slot.empty_waiters > 0
        ):
            # Same finished run is still held by overlapping empty-body callers.
            slot.empty_waiters += 1
            return slot.task
        if empty and slot is not None and slot.task.done() and _failed(slot.task):
            slot.empty_waiters += 1
            return await _claim_retry_locked(job_id, slot, slot.task, call_kwargs)
        previous = None if slot is None else slot.task
        # A successful predecessor is already finished. A failed predecessor
        # that is still registered is awaited by a payload task, then the
        # payload runs with its own edits.
        if empty:
            previous = None
        elif previous is not None and previous.done() and not _failed(previous):
            previous = None
        task = _spawn(job_id, call_kwargs, previous if not empty else None)
        if slot is None:
            slot = _Slot(task=task)
            _slots[job_id] = slot
        else:
            slot.task = task
            slot.retry_claimed_for = None
        if empty:
            slot.empty_waiters += 1
        return task


async def _claim_retry_locked(
    job_id: str,
    slot: _Slot,
    failed_task: asyncio.Task,
    call_kwargs: Dict[str, Any],
) -> asyncio.Task:
    """Caller holds the registry lock. Exactly one retry replaces ``failed_task``."""
    if slot.task is not failed_task:
        return slot.task
    if slot.retry_claimed_for is failed_task:
        return slot.task
    slot.retry_claimed_for = failed_task
    task = _spawn(job_id, call_kwargs, None)
    slot.task = task
    return task


async def _retry_or_join(
    job_id: str,
    failed_task: asyncio.Task,
    call_kwargs: Dict[str, Any],
) -> asyncio.Task:
    async with _registry_lock():
        slot = _slots.get(job_id)
        if slot is None:
            task = _spawn(job_id, call_kwargs, None)
            _slots[job_id] = _Slot(task=task, empty_waiters=1)
            return task
        if slot.task is not failed_task:
            # A retry or a later payload is already the tail. Join it.
            return slot.task
        return await _claim_retry_locked(job_id, slot, failed_task, call_kwargs)


async def _release_empty_waiter(job_id: str) -> None:
    async with _registry_lock():
        slot = _slots.get(job_id)
        if slot is None:
            return
        if slot.empty_waiters > 0:
            slot.empty_waiters -= 1
        if slot.empty_waiters == 0 and slot.task.done():
            _slots.pop(job_id, None)


async def run_persist_approved(
    *,
    job_id: str,
    user_email: str,
    credentials: Any,
    tables_overlay: Optional[list] = None,
    approved_table_ids: Optional[list] = None,
    protocol: Optional[str] = None,
) -> Dict[str, Any]:
    """Run persist-and-group off the event loop and return that job's result."""
    empty = _is_empty_body(tables_overlay, approved_table_ids)
    call_kwargs = {
        "job_id": job_id,
        "user_email": user_email,
        "credentials": credentials,
        "tables_overlay": tables_overlay,
        "approved_table_ids": approved_table_ids,
        "protocol": protocol,
    }
    task = await _register(job_id, empty=empty, call_kwargs=call_kwargs)
    joined = task
    try:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            raise
        except Exception:
            if not empty:
                raise
            retry = await _retry_or_join(job_id, task, call_kwargs)
            joined = retry
            return await asyncio.shield(retry)
    finally:
        if empty:
            await _release_empty_waiter(job_id)
        # ``joined`` stays referenced so a cancelled waiter does not drop the
        # shared task. Cleanup belongs to the task completion path.
        del joined
