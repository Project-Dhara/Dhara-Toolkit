"""Post-extract NCO child warmup gates. No live EmbeddingGemma."""
from __future__ import annotations

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import pytest

from app.workers import job_worker


@contextmanager
def _session_scope():
    yield MagicMock()


@pytest.fixture
def warm_env(monkeypatch):
    monkeypatch.setenv("DHARA_NCO_WARM_AFTER_EXTRACT", "1")
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "google/embeddinggemma-300m")
    monkeypatch.setattr(job_worker, "_nco_child_alive", lambda: False)
    monkeypatch.setattr(job_worker, "session_scope", _session_scope)


def test_flag_off_does_not_read_or_spawn(monkeypatch):
    monkeypatch.delenv("DHARA_NCO_WARM_AFTER_EXTRACT", raising=False)
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "google/embeddinggemma-300m")
    with (
        patch.object(job_worker, "_persisted_job_by_id") as load,
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(job_id="j1", source_type="pdf")
        load.assert_not_called()
        ensure.assert_not_called()


def test_model_unset_does_not_spawn(warm_env, monkeypatch):
    monkeypatch.delenv("NCO_EMBEDDING_MODEL", raising=False)
    with (
        patch.object(job_worker, "_persisted_job_by_id") as load,
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(job_id="j1", source_type="pdf")
        load.assert_not_called()
        ensure.assert_not_called()


def test_non_extract_source_does_not_spawn(warm_env):
    with (
        patch.object(job_worker, "_persisted_job_by_id") as load,
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(job_id="nco-1", source_type="nco")
        load.assert_not_called()
        ensure.assert_not_called()


@pytest.mark.parametrize("status", ["done", "completed_with_errors"])
def test_completed_extract_ensures_child(warm_env, status):
    with (
        patch.object(
            job_worker,
            "_persisted_job_by_id",
            return_value={"job_id": "extract-1", "status": status},
        ) as load,
        patch.object(
            job_worker.pdf_jobs_repo,
            "has_queued_top_level_extract_job",
            return_value=False,
        ),
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="extract-1", source_type="batch"
        )
        load.assert_called_once_with("extract-1")
        ensure.assert_called_once()


@pytest.mark.parametrize("status", ["error", "failed", "cancelled"])
def test_unsuccessful_extract_does_not_spawn(warm_env, status):
    with (
        patch.object(
            job_worker,
            "_persisted_job_by_id",
            return_value={"job_id": "extract-1", "status": status},
        ),
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="extract-1", source_type="pdf"
        )
        ensure.assert_not_called()


def test_missing_persisted_record_does_not_spawn(warm_env):
    with (
        patch.object(job_worker, "_persisted_job_by_id", return_value=None),
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="extract-1", source_type="pdf"
        )
        ensure.assert_not_called()


def test_status_is_read_for_retained_job_id(warm_env):
    seen = []

    def _load(job_id: str):
        seen.append(job_id)
        return {"job_id": job_id, "status": "done"}

    with (
        patch.object(job_worker, "_persisted_job_by_id", side_effect=_load),
        patch.object(
            job_worker.pdf_jobs_repo,
            "has_queued_top_level_extract_job",
            return_value=False,
        ),
        patch.object(job_worker, "_ensure_nco_child"),
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="retained-extract", source_type="excel"
        )
    assert seen == ["retained-extract"]


def test_queued_top_level_extract_blocks_warmup(warm_env):
    with (
        patch.object(
            job_worker,
            "_persisted_job_by_id",
            return_value={"job_id": "extract-1", "status": "done"},
        ),
        patch.object(
            job_worker.pdf_jobs_repo,
            "has_queued_top_level_extract_job",
            return_value=True,
        ),
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="extract-1", source_type="pdf"
        )
        ensure.assert_not_called()


def test_alive_child_is_not_spawned_again(warm_env, monkeypatch):
    monkeypatch.setattr(job_worker, "_nco_child_alive", lambda: True)
    job_worker._nco_proc = MagicMock(pid=42)
    with (
        patch.object(
            job_worker,
            "_persisted_job_by_id",
            return_value={"job_id": "extract-1", "status": "done"},
        ),
        patch.object(
            job_worker.pdf_jobs_repo,
            "has_queued_top_level_extract_job",
            return_value=False,
        ),
        patch.object(job_worker, "_ensure_nco_child") as ensure,
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="extract-1", source_type="pdf"
        )
        ensure.assert_not_called()


def test_child_start_failure_is_logged_and_swallowed(warm_env):
    with (
        patch.object(
            job_worker,
            "_persisted_job_by_id",
            return_value={"job_id": "extract-1", "status": "done"},
        ),
        patch.object(
            job_worker.pdf_jobs_repo,
            "has_queued_top_level_extract_job",
            return_value=False,
        ),
        patch.object(
            job_worker, "_ensure_nco_child", side_effect=RuntimeError("spawn failed")
        ),
    ):
        job_worker._maybe_rewarm_nco_after_extract(
            job_id="extract-1", source_type="pdf"
        )


def test_claim_and_run_one_rewarms_retained_job(warm_env, monkeypatch):
    claimed = {"job_id": "extract-9", "source_type": "csv"}
    monkeypatch.setattr(job_worker.time, "sleep", lambda _s: None)
    with (
        patch.object(
            job_worker.pdf_jobs_repo, "claim_next_queued_job", return_value=claimed
        ),
        patch.object(job_worker, "_process_claimed") as process,
        patch.object(job_worker, "_maybe_rewarm_nco_after_extract") as rewarm,
        patch.object(job_worker, "_set_status"),
    ):
        assert job_worker.claim_and_run_one() is True
        process.assert_called_once_with(claimed)
        rewarm.assert_called_once_with(job_id="extract-9", source_type="csv")


def test_pdf_claim_still_preempts_idle_child(warm_env, monkeypatch):
    claimed = {"job_id": "extract-2", "source_type": "pdf"}
    monkeypatch.setattr(job_worker, "_nco_busy", False)
    monkeypatch.setattr(job_worker, "_nco_child_alive", lambda: True)
    monkeypatch.setattr(job_worker.time, "sleep", lambda _s: None)
    with (
        patch.object(
            job_worker.pdf_jobs_repo, "claim_next_queued_job", return_value=claimed
        ),
        patch.object(job_worker, "_terminate_nco_child") as terminate,
        patch.object(job_worker, "_process_claimed"),
        patch.object(job_worker, "_maybe_rewarm_nco_after_extract"),
        patch.object(job_worker, "_set_status"),
    ):
        assert job_worker.claim_and_run_one() is True
        terminate.assert_called_once_with(reason="PDF claim preempts idle NCO child")
