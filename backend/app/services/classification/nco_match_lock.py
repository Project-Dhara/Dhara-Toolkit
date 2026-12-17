"""Process-wide Suggest matching lock.

Lock order (never reverse):
1. ``MATCH_LOCK``
2. ``nco_embedder._EMBEDDER_LOCK``

Idle unload, matching, persist, and working-set writers all import this same
``MATCH_LOCK`` object. Never acquire ``_EMBEDDER_LOCK`` and then wait for
``MATCH_LOCK``.

The lock is per-process. Docker Suggest matching runs in the API process;
desktop Suggest matching runs in the job-worker process. Those matchers are
not meant to share one database and match at the same time. Docker Compose
starts a single uvicorn process with no ``--workers``.
"""
from __future__ import annotations

import threading
from contextlib import contextmanager

# One process-wide lock. Hold it from working-set load through persist.
MATCH_LOCK = threading.RLock()

_MATCH_DEPTH = 0
_MATCH_DEPTH_GUARD = threading.Lock()


def match_in_progress() -> bool:
    with _MATCH_DEPTH_GUARD:
        return _MATCH_DEPTH > 0


def begin_match() -> None:
    global _MATCH_DEPTH
    with _MATCH_DEPTH_GUARD:
        _MATCH_DEPTH += 1


def end_match() -> None:
    global _MATCH_DEPTH
    with _MATCH_DEPTH_GUARD:
        if _MATCH_DEPTH > 0:
            _MATCH_DEPTH -= 1


@contextmanager
def match_section():
    """Mark a Suggest match as in progress so idle unload cannot fire mid-match."""
    begin_match()
    try:
        yield
    finally:
        end_match()


@contextmanager
def match_lifecycle():
    """Hold the shared lock for load → match → persist, and mark the match active."""
    with MATCH_LOCK:
        with match_section():
            yield
