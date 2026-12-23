"""Fixtures for the file → catalogue e2e suite (see README.md here)."""
from __future__ import annotations

import uuid

import pytest


@pytest.fixture(scope="session")
def e2e_api(pg_url, tmp_path_factory):
    """TestClient + a data-steward JWT for the file → catalogue e2e tests.

    Inline jobs, LLM keys cleared (so runs are deterministic), and a private
    data dir. ``tests.e2e.harness.flow.use_channel`` switches web/desktop per test.
    """
    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine

    from app.core import security as _auth
    from app.core.config import clear_settings_cache
    from app.db.repositories import organisations as org_repo
    from app.db.repositories import users as user_repo
    from app.db.session import session_scope
    from app.main import app
    from app.services.classification import column_match_probe
    from tests.e2e.harness.flow import LLM_ENV_KEYS

    data_dir = tmp_path_factory.mktemp("e2e_data")
    mp = pytest.MonkeyPatch()
    mp.setenv("DHARA_INLINE_JOBS", "1")
    mp.delenv("DHARA_DESKTOP", raising=False)
    mp.setenv("UPLOAD_ARCHIVE_PATH", str(data_dir))
    mp.setenv("DHARA_DATA_DIR", str(data_dir))
    mp.setenv("STORAGE_LOCAL_PATH", str(data_dir / "object_store"))
    mp.setattr(column_match_probe, "_CACHE_DIR", data_dir / "classify_probe_cache")
    for key in LLM_ENV_KEYS:
        mp.delenv(key, raising=False)
    clear_settings_cache()
    email = f"e2e-{uuid.uuid4().hex[:8]}@example.gov.in"
    with session_scope() as session:
        user = user_repo.create_user(
            session, email, _auth.hash_password("e2e-steward-pass-123"), "E2E Steward", "DES"
        )
        org_repo.ensure_membership(session, user, role="data_steward")
        uid = user.id
    headers = {"Authorization": f"Bearer {_auth.create_token(uid, email=email)}"}
    engine = create_engine(pg_url, pool_pre_ping=True)
    with TestClient(app) as client:
        yield client, headers, engine
    engine.dispose()
    mp.undo()
    clear_settings_cache()
