"""Real-PostgreSQL integration fixtures.

Run locally with ``docker compose up postgres``, then (from backend/)::

    DATABASE_URL=postgresql://dhara:...@localhost:5432/dhara alembic upgrade head
    DATABASE_URL=... pytest -m postgres

Without a reachable, migrated database the tests skip with a reason. In CI
(``DHARA_REQUIRE_FULL_MATRIX=1``) any skip fails the run instead.
"""
from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import create_engine, text

REQUIRE_FULL = os.environ.get("DHARA_REQUIRE_FULL_MATRIX") == "1"


def skip_or_fail(reason: str):
    if REQUIRE_FULL:
        pytest.fail(f"required integration prerequisite missing: {reason}")
    pytest.skip(reason)


@pytest.fixture(scope="session")
def pg_url() -> str:
    from app.core.config import normalize_database_url

    raw = os.environ.get("DATABASE_URL") or ""
    if not raw.startswith("postgres"):
        skip_or_fail("DATABASE_URL is not a PostgreSQL URL")
    url = normalize_database_url(raw)
    try:
        engine = create_engine(url, pool_pre_ping=True)
        with engine.connect() as conn:
            has_col = conn.execute(
                text(
                    "SELECT 1 FROM information_schema.columns "
                    "WHERE table_name = 'pdf_tables' AND column_name = 'cache_rev'"
                )
            ).first()
        engine.dispose()
    except Exception as exc:  # pragma: no cover - environment dependent
        skip_or_fail(f"PostgreSQL not reachable: {exc}")
    if not has_col:
        skip_or_fail("database not migrated (run `alembic upgrade head`)")
    return url


@pytest.fixture
def pg_engine(pg_url):
    engine = create_engine(pg_url, pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture(scope="module")
def catalog_steward_api(pg_url, tmp_path_factory):
    """TestClient + steward JWT with inline jobs and LLM keys cleared.

    Used by catalogue golden tests. The edit-matrix fixture stays local so
    that 80-case suite keeps its own temp dir name and user email prefix.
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
    from tests.catalog_golden.steward_flow import LLM_ENV_KEYS

    data_dir = tmp_path_factory.mktemp("catalog_golden_data")
    mp = pytest.MonkeyPatch()
    mp.setenv("DHARA_INLINE_JOBS", "1")
    mp.setenv("UPLOAD_ARCHIVE_PATH", str(data_dir))
    mp.setenv("DHARA_DATA_DIR", str(data_dir))
    mp.setenv("STORAGE_LOCAL_PATH", str(data_dir / "object_store"))
    mp.setattr(column_match_probe, "_CACHE_DIR", data_dir / "classify_probe_cache")
    for key in LLM_ENV_KEYS:
        mp.delenv(key, raising=False)
    clear_settings_cache()
    email = f"catalog-golden-{uuid.uuid4().hex[:8]}@example.gov.in"
    with session_scope() as session:
        user = user_repo.create_user(
            session, email, _auth.hash_password("catalog-golden-pass-123"), "CatalogGolden", "DES"
        )
        org_repo.ensure_membership(session, user, role="data_steward")
        uid = user.id
    headers = {"Authorization": f"Bearer {_auth.create_token(uid, email=email)}"}
    engine = create_engine(pg_url, pool_pre_ping=True)
    with TestClient(app) as client:
        yield client, headers, engine, data_dir
    engine.dispose()
    mp.undo()
    clear_settings_cache()


@pytest.fixture
def pg_user(pg_engine) -> str:
    email = f"it-{uuid.uuid4().hex[:8]}@example.com"
    with pg_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO users (email, password_hash, name) "
                "VALUES (:e, 'x', 'Integration') ON CONFLICT DO NOTHING"
            ),
            {"e": email},
        )
    return email
