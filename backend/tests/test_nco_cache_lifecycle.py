"""Stage 1: keep EmbeddingGemma warm across index/catalogue cache clears."""

from __future__ import annotations

import threading
import time

import pytest

from app.services.classification import nco_embedder
from app.services.classification import nco_matching
from app.services.classification import nco_pipeline
from app.services.classification.nco_match_lock import MATCH_LOCK, match_section


class _FakeModel:
    pass


@pytest.fixture(autouse=True)
def _no_leftover_idle_timer():
    """Cancel any idle-unload timer a test started and drop the fake model.

    ``_fire`` reschedules a real ``threading.Timer`` while a match is in
    progress; left running it would unload the embedder in a later test.
    """
    yield
    nco_embedder.clear_embedder()


def _install_warm_embedder(monkeypatch):
    nco_embedder.clear_embedder()
    nco_embedder._EMBEDDER = _FakeModel()
    nco_embedder._EMBEDDER_TRIED = True
    nco_embedder._EMBEDDER_LAST_USED = time.monotonic()
    monkeypatch.setenv("NCO_EMBEDDING_IDLE_SEC", "480")
    return nco_embedder._EMBEDDER


def test_clear_index_cache_keeps_warm_embedder(monkeypatch):
    warm = _install_warm_embedder(monkeypatch)
    nco_pipeline._INDEX_CACHE["nco_2015"] = {
        "fingerprint": "stale",
        "standard_key": "nco_2015",
        "index": {"docs": [], "hierarchy": {"docs": []}},
        "last_used": 0,
    }
    nco_pipeline.clear_index_cache()
    assert nco_pipeline._INDEX_CACHE == {}
    assert nco_embedder._EMBEDDER is warm


def test_clear_codes_cache_keeps_warm_embedder(monkeypatch):
    warm = _install_warm_embedder(monkeypatch)
    nco_pipeline._INDEX_CACHE["nco_2015"] = {
        "fingerprint": "keep",
        "standard_key": "nco_2015",
        "index": {"docs": [], "hierarchy": {"docs": []}},
        "last_used": 0,
    }
    nco_matching.clear_codes_cache()
    assert nco_embedder._EMBEDDER is warm
    assert "nco_2015" in nco_pipeline._INDEX_CACHE


def test_idle_unload_skips_while_match_in_progress(monkeypatch):
    warm = _install_warm_embedder(monkeypatch)
    monkeypatch.setenv("NCO_EMBEDDING_IDLE_SEC", "1")
    nco_embedder._EMBEDDER_LAST_USED = time.monotonic() - 30
    with match_section():
        nco_embedder._schedule_idle_unload()
        # Fire immediately by calling the timer callback path.
        timer = nco_embedder._IDLE_TIMER
        assert timer is not None
        timer.cancel()
        timer.function()
        assert nco_embedder._EMBEDDER is warm
        # _fire rescheduled a real timer because a match is in progress.
        rescheduled = nco_embedder._IDLE_TIMER
        assert isinstance(rescheduled, threading.Timer) and rescheduled is not timer


def test_idle_unload_skips_when_recently_used(monkeypatch):
    warm = _install_warm_embedder(monkeypatch)
    monkeypatch.setenv("NCO_EMBEDDING_IDLE_SEC", "30")
    nco_embedder.touch_embedder_used()
    timer = nco_embedder._IDLE_TIMER
    assert timer is not None
    timer.cancel()
    timer.function()
    assert nco_embedder._EMBEDDER is warm


def test_idle_unload_fires_when_idle(monkeypatch):
    _install_warm_embedder(monkeypatch)
    monkeypatch.setenv("NCO_EMBEDDING_IDLE_SEC", "1")
    nco_embedder._EMBEDDER_LAST_USED = time.monotonic() - 30
    nco_embedder._schedule_idle_unload()
    timer = nco_embedder._IDLE_TIMER
    assert timer is not None
    timer.cancel()
    timer.function()
    assert nco_embedder._EMBEDDER is None
    nco_embedder.clear_embedder()


def test_idle_unload_lock_order_takes_match_lock_first(monkeypatch):
    _install_warm_embedder(monkeypatch)
    order = []

    class _TrackingLock:
        def __init__(self, name, inner):
            self.name = name
            self.inner = inner

        def __enter__(self):
            order.append(self.name)
            return self.inner.__enter__()

        def __exit__(self, *args):
            return self.inner.__exit__(*args)

    monkeypatch.setattr(
        "app.services.classification.nco_match_lock.MATCH_LOCK",
        _TrackingLock("match", MATCH_LOCK),
    )
    monkeypatch.setattr(
        nco_embedder,
        "_EMBEDDER_LOCK",
        _TrackingLock("embedder", nco_embedder._EMBEDDER_LOCK),
    )
    monkeypatch.setenv("NCO_EMBEDDING_IDLE_SEC", "1")
    nco_embedder._EMBEDDER_LAST_USED = time.monotonic() - 30
    nco_embedder._schedule_idle_unload()
    timer = nco_embedder._IDLE_TIMER
    assert timer is not None
    timer.cancel()
    order.clear()
    timer.function()
    assert order[:2] == ["match", "embedder"]
    nco_embedder.clear_embedder()
