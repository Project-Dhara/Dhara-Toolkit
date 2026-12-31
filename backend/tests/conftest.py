"""Shared pytest bootstrap — required env before the app is imported."""
from __future__ import annotations

import os

# Must run before test modules import ``main`` / ``app.main``.
os.environ.setdefault("JWT_SECRET", "test-jwt-secret-for-pytest")
# Tests load the LGD directory when they need it, not at app startup.
os.environ.setdefault("LGD_WARM_ON_STARTUP", "0")
os.environ.setdefault(
    "DATABASE_URL",
    "postgresql://dhara:dhara_local_password@localhost:5432/dhara",
)

import sys  # noqa: E402

import pytest  # noqa: E402

# Postgres fixtures (pg_url, pg_engine, pg_user) for integration/ and e2e/.
pytest_plugins = ["tests.support.postgres"]

_NCO_MATCHING = "app.services.classification.nco_matching"


@pytest.fixture(autouse=True)
def _restore_active_standard():
    """Undo any test's change to the process-wide active standard.

    ``set_active_config_key`` is module-global, and ``capture_match_recipe``
    reads it, so a test that leaves NIC active silently switches later NCO
    tests onto the NIC recipe (wider top-k, NIC weights).
    """
    mod = sys.modules.get(_NCO_MATCHING)
    before = getattr(mod, "_ACTIVE_CONFIG_KEY", None) if mod else None
    yield
    mod = sys.modules.get(_NCO_MATCHING)
    if mod is None:
        return
    target = before or "nco_2015"
    if getattr(mod, "_ACTIVE_CONFIG_KEY", None) != target:
        mod.set_active_config_key(target)
