"""Continue grouping must not freeze Dashboard, Catalogue, or other page requests."""

from __future__ import annotations

import asyncio
import threading
import time
import uuid

import pytest
from httpx import ASGITransport, AsyncClient

from app.api.dependencies import get_db, require_user
from app.api.routes import dashboard as dashboard_routes
from app.core.exceptions import AppError
from app.main import app
from app.services.credentials.service import LlmCredentials
from app.services.jobs import persist_approved_gate as gate
from app.services.jobs.review_store import ReviewStoreUnavailable

pytestmark = pytest.mark.asyncio


def _user():
    from app.api.dependencies import CurrentUser
    from app.db.models.organisation import ROLE_DATA_STEWARD

    return CurrentUser(
        id=uuid.uuid4(),
        email="steward@example.com",
        organisation_id=uuid.uuid4(),
        role=ROLE_DATA_STEWARD,
    )


def _creds():
    return LlmCredentials(api_key=None, provider=None)


@pytest.fixture(autouse=True)
def _reset_gate():
    gate.reset_persist_approved_gate()
    yield
    gate.reset_persist_approved_gate()
    app.dependency_overrides.clear()


@pytest.fixture
def api_user(monkeypatch):
    user = _user()

    def _db():
        yield None

    app.dependency_overrides[require_user] = lambda: user
    app.dependency_overrides[get_db] = _db
    monkeypatch.setattr(
        "app.api.routes.pdf.resolve_llm_credentials",
        lambda *args, **kwargs: _creds(),
    )
    return user


class _Hold:
    def __init__(self):
        self.started = threading.Event()
        self.release = threading.Event()
        self.calls = []
        self.active = 0
        self.max_active = 0
        self.lock = threading.Lock()
        self.fail_times = 0
        self.error = None

    def __call__(self, **kwargs):
        with self.lock:
            self.calls.append(kwargs)
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            call_no = len(self.calls)
        self.started.set()
        try:
            if not self.release.wait(timeout=5):
                raise TimeoutError("grouping hold was not released")
            if self.error is not None and call_no <= self.fail_times:
                raise self.error
            return {
                "job_id": kwargs["job_id"],
                "tables_overlay": kwargs.get("tables_overlay"),
                "approved_table_ids": kwargs.get("approved_table_ids"),
                "call": call_no,
            }
        finally:
            with self.lock:
                self.active -= 1


async def _client():
    return AsyncClient(transport=ASGITransport(app=app), base_url="http://test")


async def _wait_started(hold: _Hold):
    ok = await asyncio.to_thread(hold.started.wait, 2)
    assert ok, "grouping worker did not start"


async def test_dashboard_responds_while_grouping_runs(api_user, monkeypatch):
    hold = _Hold()
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)

    class _Scope:
        def __enter__(self):
            return object()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(dashboard_routes, "session_scope", lambda: _Scope())
    monkeypatch.setattr(
        dashboard_routes,
        "list_dashboard",
        lambda *args, **kwargs: {"rows": [], "stats": {}},
    )
    monkeypatch.setattr(
        dashboard_routes.pdf_jobs_repo,
        "list_dashboard_job_summaries",
        lambda *args, **kwargs: [],
    )

    async with await _client() as client:
        grouping = asyncio.create_task(
            client.post(
                "/api/pdf/jobs/job-dash/persist-approved",
                json={"tables": [{"table_id": "t1"}]},
            )
        )
        await _wait_started(hold)
        started = time.monotonic()
        response = await client.get("/api/dashboard")
        elapsed = time.monotonic() - started
        assert response.status_code == 200
        assert elapsed < 1.0
        assert not grouping.done()
        hold.release.set()
        done = await grouping
        assert done.status_code == 200
        assert done.json()["job_id"] == "job-dash"


async def test_catalogue_responds_while_grouping_runs(api_user, monkeypatch):
    hold = _Hold()
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)
    monkeypatch.setattr(
        "app.api.routes.catalogue_browse.query_catalogue_groups",
        lambda *args, **kwargs: [],
    )

    class _Scope:
        def __enter__(self):
            return object()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr("app.api.routes.catalogue_browse.session_scope", lambda: _Scope())

    async with await _client() as client:
        grouping = asyncio.create_task(
            client.post(
                "/api/pdf/jobs/job-cat/persist-approved",
                json={"tables": [{"table_id": "t1"}]},
            )
        )
        await _wait_started(hold)
        started = time.monotonic()
        response = await client.get("/api/catalogue/groups")
        elapsed = time.monotonic() - started
        assert response.status_code == 200
        assert response.json() == {"groups": []}
        assert elapsed < 1.0
        assert not grouping.done()
        hold.release.set()
        done = await grouping
        assert done.status_code == 200


async def test_overlapping_empty_persists_group_once(monkeypatch):
    hold = _Hold()
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)

    first = asyncio.create_task(
        gate.run_persist_approved(
            job_id="job-join",
            user_email="steward@example.com",
            credentials=_creds(),
        )
    )
    await _wait_started(hold)
    second = asyncio.create_task(
        gate.run_persist_approved(
            job_id="job-join",
            user_email="steward@example.com",
            credentials=_creds(),
        )
    )
    await asyncio.sleep(0.05)
    assert len(hold.calls) == 1
    hold.release.set()
    left, right = await asyncio.gather(first, second)
    assert left == right
    assert len(hold.calls) == 1


async def test_failed_grouping_retries_once_for_empty_waiters(monkeypatch):
    hold = _Hold()
    hold.fail_times = 1
    hold.error = RuntimeError("merge failed")
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)

    callers = [
        asyncio.create_task(
            gate.run_persist_approved(
                job_id="job-retry",
                user_email="steward@example.com",
                credentials=_creds(),
            )
        )
        for _ in range(3)
    ]
    await _wait_started(hold)
    await asyncio.sleep(0.05)
    hold.release.set()
    results = await asyncio.gather(*callers)
    assert len(hold.calls) == 2
    assert results[0] == results[1] == results[2]
    assert results[0]["call"] == 2


async def test_payload_waits_and_keeps_its_own_preview_edits(monkeypatch):
    order = []
    release_first = threading.Event()
    first_started = threading.Event()

    def _persist(**kwargs):
        payload = kwargs.get("tables_overlay")
        order.append(payload)
        if payload == [{"table_id": "first"}]:
            first_started.set()
            assert release_first.wait(timeout=5)
        return {"tables_overlay": payload}

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _persist)

    first = asyncio.create_task(
        gate.run_persist_approved(
            job_id="job-order",
            user_email="steward@example.com",
            credentials=_creds(),
            tables_overlay=[{"table_id": "first"}],
        )
    )
    assert await asyncio.to_thread(first_started.wait, 2)
    second = asyncio.create_task(
        gate.run_persist_approved(
            job_id="job-order",
            user_email="steward@example.com",
            credentials=_creds(),
            tables_overlay=[{"table_id": "second"}],
        )
    )
    await asyncio.sleep(0.05)
    assert order == [[{"table_id": "first"}]]
    assert not second.done()
    release_first.set()
    first_result, second_result = await asyncio.gather(first, second)
    assert first_result["tables_overlay"] == [{"table_id": "first"}]
    assert second_result["tables_overlay"] == [{"table_id": "second"}]
    assert order == [[{"table_id": "first"}], [{"table_id": "second"}]]


async def test_sequential_continue_groups_again(monkeypatch):
    calls = []

    def _persist(**kwargs):
        calls.append(kwargs["job_id"])
        return {"job_id": kwargs["job_id"], "n": len(calls)}

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _persist)
    first = await gate.run_persist_approved(
        job_id="job-seq",
        user_email="steward@example.com",
        credentials=_creds(),
        tables_overlay=[{"table_id": "t1"}],
    )
    second = await gate.run_persist_approved(
        job_id="job-seq",
        user_email="steward@example.com",
        credentials=_creds(),
        tables_overlay=[{"table_id": "t1"}],
    )
    assert first["n"] == 1
    assert second["n"] == 2
    assert calls == ["job-seq", "job-seq"]
    assert gate.registry_task("job-seq") is None


async def test_cancelled_request_leaves_grouping_joinable(monkeypatch):
    hold = _Hold()
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)

    waiter = asyncio.create_task(
        gate.run_persist_approved(
            job_id="job-cancel",
            user_email="steward@example.com",
            credentials=_creds(),
            tables_overlay=[{"table_id": "t1"}],
        )
    )
    await _wait_started(hold)
    waiter.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiter
    shared = gate.registry_task("job-cancel")
    assert shared is not None
    assert not shared.done()
    joiner = asyncio.create_task(
        gate.run_persist_approved(
            job_id="job-cancel",
            user_email="steward@example.com",
            credentials=_creds(),
        )
    )
    await asyncio.sleep(0.05)
    assert len(hold.calls) == 1
    hold.release.set()
    result = await joiner
    assert result["job_id"] == "job-cancel"
    assert len(hold.calls) == 1


async def test_cancelled_waiter_does_not_leave_unhandled_task_error(monkeypatch):
    hold = _Hold()
    hold.fail_times = 1
    hold.error = RuntimeError("late failure")
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)

    seen = []
    loop = asyncio.get_running_loop()
    previous = loop.get_exception_handler()

    def _handler(loop, context):
        seen.append(context)
        if previous is not None:
            previous(loop, context)

    loop.set_exception_handler(_handler)
    try:
        waiter = asyncio.create_task(
            gate.run_persist_approved(
                job_id="job-unhandled",
                user_email="steward@example.com",
                credentials=_creds(),
                tables_overlay=[{"table_id": "t1"}],
            )
        )
        await _wait_started(hold)
        waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await waiter
        hold.release.set()
        shared = gate.registry_task("job-unhandled")
        assert shared is not None
        with pytest.raises(RuntimeError, match="late failure"):
            await shared
        await asyncio.sleep(0.05)
        assert not any(
            "exception was never retrieved" in str(item.get("message", "")).lower()
            or "never retrieved" in str(item).lower()
            for item in seen
        )
    finally:
        loop.set_exception_handler(previous)


async def test_semaphore_released_after_success_and_failure(monkeypatch):
    def _ok(**kwargs):
        return {"job_id": kwargs["job_id"]}

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _ok)
    await gate.run_persist_approved(
        job_id="job-sem-ok",
        user_email="steward@example.com",
        credentials=_creds(),
        tables_overlay=[],
    )
    assert gate.grouping_slots_held() == 0

    def _boom(**kwargs):
        raise AppError("no tables", status_code=400)

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _boom)
    with pytest.raises(AppError):
        await gate.run_persist_approved(
            job_id="job-sem-fail",
            user_email="steward@example.com",
            credentials=_creds(),
            tables_overlay=[],
        )
    assert gate.grouping_slots_held() == 0
    # A later job can still take the slot.
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _ok)
    again = await gate.run_persist_approved(
        job_id="job-sem-next",
        user_email="steward@example.com",
        credentials=_creds(),
        tables_overlay=[],
    )
    assert again["job_id"] == "job-sem-next"
    assert gate.grouping_slots_held() == 0


async def test_failed_operation_does_not_leave_stale_registry_entry(monkeypatch):
    def _boom(**kwargs):
        raise RuntimeError("persist failed")

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _boom)
    with pytest.raises(RuntimeError, match="persist failed"):
        await gate.run_persist_approved(
            job_id="job-stale",
            user_email="steward@example.com",
            credentials=_creds(),
            tables_overlay=[{"table_id": "t1"}],
        )
    await asyncio.sleep(0.05)
    assert gate.registry_task("job-stale") is None

    calls = []

    def _ok(**kwargs):
        calls.append(kwargs["job_id"])
        return {"job_id": kwargs["job_id"]}

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _ok)
    result = await gate.run_persist_approved(
        job_id="job-stale",
        user_email="steward@example.com",
        credentials=_creds(),
        tables_overlay=[{"table_id": "t1"}],
    )
    assert result["job_id"] == "job-stale"
    assert calls == ["job-stale"]


async def test_two_jobs_share_one_grouping_slot(api_user, monkeypatch):
    hold = _Hold()
    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", hold)

    class _Scope:
        def __enter__(self):
            return object()

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(dashboard_routes, "session_scope", lambda: _Scope())
    monkeypatch.setattr(
        dashboard_routes,
        "list_dashboard",
        lambda *args, **kwargs: {"rows": [], "stats": {}},
    )
    monkeypatch.setattr(
        dashboard_routes.pdf_jobs_repo,
        "list_dashboard_job_summaries",
        lambda *args, **kwargs: [],
    )

    async with await _client() as client:
        first = asyncio.create_task(
            client.post(
                "/api/pdf/jobs/job-a/persist-approved",
                json={"tables": [{"table_id": "a"}]},
            )
        )
        await _wait_started(hold)
        second = asyncio.create_task(
            client.post(
                "/api/pdf/jobs/job-b/persist-approved",
                json={"tables": [{"table_id": "b"}]},
            )
        )
        await asyncio.sleep(0.1)
        assert hold.max_active == 1
        assert len(hold.calls) == 1
        response = await client.get("/api/dashboard")
        assert response.status_code == 200
        assert not first.done()
        assert not second.done()
        hold.release.set()
        one, two = await asyncio.gather(first, second)
        assert one.status_code == 200
        assert two.status_code == 200
        assert hold.max_active == 1
        assert len(hold.calls) == 2
        assert gate.grouping_slots_held() == 0


async def test_review_store_unavailable_returns_503(api_user, monkeypatch):
    def _unavailable(**kwargs):
        raise ReviewStoreUnavailable("review store busy")

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _unavailable)
    async with await _client() as client:
        response = await client.post(
            "/api/pdf/jobs/job-503/persist-approved",
            json={"tables": [{"table_id": "t1"}]},
        )
    assert response.status_code == 503
    assert response.json()["detail"] == "review store busy"


async def test_app_error_keeps_status_and_detail(api_user, monkeypatch):
    def _reject(**kwargs):
        raise AppError("No tables were extracted", status_code=400)

    monkeypatch.setattr(gate.pdf_review, "persist_approved_and_group", _reject)
    async with await _client() as client:
        response = await client.post("/api/pdf/jobs/job-app/persist-approved")
    assert response.status_code == 400
    assert response.json()["detail"] == "No tables were extracted"
