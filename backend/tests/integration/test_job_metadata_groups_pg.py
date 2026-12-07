"""An upload job resolves to its own catalogue metadata groups (Dashboard → Classify)."""
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.db.repositories import pdf_jobs as repo

pytestmark = pytest.mark.postgres


def _uid() -> str:
    return uuid.uuid4().hex[:10]


@pytest.fixture
def db(pg_engine):
    with Session(pg_engine) as session:
        yield session
        session.rollback()


def _job(session, email, tables):
    job_id = f"job-{_uid()}"
    session.execute(
        text("INSERT INTO pdf_jobs (job_id, user_email) VALUES (:j, :e)"),
        {"j": job_id, "e": email},
    )
    for tid in tables:
        session.execute(
            text("INSERT INTO pdf_tables (id, job_id, table_id) VALUES (:id, :j, :t)"),
            {"id": str(uuid.uuid4()), "j": job_id, "t": tid},
        )
    return job_id


def _group(session, email, table_ids):
    mid = f"AUTO-{_uid()}"
    session.execute(
        text("INSERT INTO metadata_groups (metadata_id, title, user_email) VALUES (:m, 'g', :e)"),
        {"m": mid, "e": email},
    )
    for tid in table_ids:
        session.execute(
            text(
                "INSERT INTO datasets (dataset_id, table_id, metadata_id, user_email) "
                "VALUES (:d, :t, :m, :e)"
            ),
            {"d": tid, "t": tid, "m": mid, "e": email},
        )
    return mid


def test_unpushed_job_has_no_groups(db):
    email = f"u-{_uid()}@x.gov.in"
    job = _job(db, email, [f"T{_uid()}"])
    assert repo.get_job_metadata_ids(db, job, email) == ([], "none")


def test_older_job_links_through_its_pushed_tables(db):
    email = f"u-{_uid()}@x.gov.in"
    a, b, c = (f"T{_uid()}" for _ in range(3))
    job = _job(db, email, [a, b, c])
    g1 = _group(db, email, [a, b])
    g2 = _group(db, email, [c])
    _group(db, email, [f"T{_uid()}"])  # another upload's group
    ids, source = repo.get_job_metadata_ids(db, job, email)
    assert source == "linked"
    assert sorted(ids) == sorted([g1, g2])


def test_table_id_shared_with_another_job_is_not_attributed(db):
    email = f"u-{_uid()}@x.gov.in"
    shared, own = f"T{_uid()}", f"T{_uid()}"
    job = _job(db, email, [shared, own])
    _job(db, email, [shared])
    _group(db, email, [shared])
    g_own = _group(db, email, [own])
    assert repo.get_job_metadata_ids(db, job, email) == ([g_own], "linked")


def test_recorded_ids_win_and_skip_deleted_groups(db):
    email = f"u-{_uid()}@x.gov.in"
    t = f"T{_uid()}"
    job = _job(db, email, [t])
    _group(db, email, [t])
    g_new = _group(db, email, [])
    assert repo.set_job_metadata_ids(db, job, email, [g_new, "AUTO-gone"]) is True
    assert repo.get_job_metadata_ids(db, job, email) == ([g_new], "recorded")


def test_record_requires_job_owner(db):
    email = f"u-{_uid()}@x.gov.in"
    job = _job(db, email, [])
    assert repo.set_job_metadata_ids(db, job, "someone-else@x.gov.in", ["AUTO-x"]) is False
    assert repo.set_job_metadata_ids(db, job, email, []) is False
