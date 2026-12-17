"""Draft vs published Catalogue visibility and Dashboard Published gating."""
from __future__ import annotations

import asyncio
import inspect
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import MagicMock

import app.api.routes.dashboard as dash
import app.db.repositories.catalogue as catalogue_repo
from app.api.routes.dashboard import _pdf_dashboard_row
from app.db.models.catalogue import MetadataGroup
from app.db.repositories import datasets as datasets_repo


def test_metadata_group_model_defaults_unpublished():
    col = MetadataGroup.__table__.c.catalogue_published
    assert col.nullable is False
    # New Metadata Save rows start hidden from Catalogue lists.
    assert str(col.server_default.arg).lower() in {"false", "0", "f"}


def test_push_insert_writes_catalogue_published_false():
    src = inspect.getsource(datasets_repo)
    assert "catalogue_published" in src
    # Literal false on INSERT (not a bind param that could default true).
    assert "CAST(:organisation_id AS uuid), false" in src


def test_list_and_search_require_catalogue_published():
    list_src = inspect.getsource(catalogue_repo.list_catalogue_groups)
    datasets_src = inspect.getsource(catalogue_repo.list_catalogue_datasets)
    search_src = inspect.getsource(catalogue_repo.search_catalogue_datasets)
    get_src = inspect.getsource(catalogue_repo.get_catalogue_dataset)
    get_group_src = inspect.getsource(catalogue_repo.get_catalogue_group)

    for src in (list_src, datasets_src):
        assert "catalogue_published" in src
        assert "true" in src

    # Search goes through list_catalogue_datasets (published filter).
    assert "list_catalogue_datasets" in search_src

    # Access/MCP default: published_only=True.
    assert "published_only: bool = True" in get_src
    assert "catalogue_published" in get_src

    # Classify / get-by-id: no published filter on known metadata_id.
    assert "catalogue_published" not in get_group_src


def test_mark_catalogue_published_updates_and_filters():
    session = MagicMock()
    returning = MagicMock()
    returning.fetchall.return_value = [("META-DRAFT",)]
    session.execute.return_value = returning

    updated = catalogue_repo.mark_catalogue_published(
        session, ["META-DRAFT", ""], user_email="steward@example.com"
    )
    assert updated == ["META-DRAFT"]
    sql = str(session.execute.call_args[0][0])
    assert "catalogue_published = true" in sql
    params = session.execute.call_args[0][1]
    assert params["ids"] == ["META-DRAFT"]
    assert params["email"] == "steward@example.com"

    session.execute.reset_mock()
    published_rows = MagicMock()
    published_rows.fetchall.return_value = [("META-LIVE",)]
    session.execute.return_value = published_rows
    visible = catalogue_repo.metadata_ids_catalogue_published(
        session, ["META-LIVE", "META-DRAFT"]
    )
    assert visible == {"META-LIVE"}
    sql2 = str(session.execute.call_args[0][0])
    assert "catalogue_published" in sql2


def test_pdf_dashboard_row_step7_is_published_chip():
    job = {
        "job_id": "j-pub",
        "filename": "release.pdf",
        "status": "done",
        "percent": 100,
        "needs_review_count": 0,
        "table_count": 3,
    }
    row7 = _pdf_dashboard_row(job, "saved", 7)
    assert row7["status_key"] == "published"
    row6 = _pdf_dashboard_row(job, "saved", 6)
    assert row6["status_key"] == "harmonisation_review"


def _dashboard_with_published(
    monkeypatch,
    summaries,
    published_job_ids,
    *,
    catalogue_rows=None,
    job_metadata_ids=None,
):
    job_metadata_ids = job_metadata_ids or {}

    @contextmanager
    def _scope():
        yield None

    monkeypatch.setattr(dash, "session_scope", _scope)
    monkeypatch.setattr(
        dash,
        "list_dashboard",
        lambda s, e: {"stats": {}, "rows": list(catalogue_rows or [])},
    )
    monkeypatch.setattr(
        dash.pdf_jobs_repo, "list_dashboard_job_summaries", lambda s, **kw: summaries
    )
    monkeypatch.setattr(
        dash.pdf_jobs_repo,
        "get_job_metadata_id_list",
        lambda s, jid, email: list(job_metadata_ids.get(jid, [])),
    )
    monkeypatch.setattr(dash, "_pdf_jobs", {})

    def _is_published(session, job_id, user_email, pipeline_step):
        return job_id in published_job_ids

    monkeypatch.setattr(
        "app.db.repositories.catalogue.job_is_dashboard_published",
        _is_published,
    )
    user = SimpleNamespace(email="a@b.c", organisation_id=uuid.uuid4())
    return asyncio.run(dash.get_dashboard(user))


def _summary(job_id, filename, **extra):
    return {
        "job_id": job_id,
        "filename": filename,
        "status": "done",
        "percent": 100,
        "created_at": 1.0,
        "updated_at": 1.0,
        "table_count": 2,
        "extracted_table_count": 2,
        "needs_review_count": 0,
        **extra,
    }


def test_dashboard_step7_without_catalogue_publish_stays_harmonisation(monkeypatch):
    out = _dashboard_with_published(
        monkeypatch,
        [_summary("j1", "births.pdf", pipeline_step=7, grouping_status="saved")],
        published_job_ids=set(),
    )
    assert len(out["rows"]) == 1
    assert out["rows"][0]["status_key"] == "harmonisation_review"
    assert out["rows"][0]["status"] == "Harmonisation"
    assert out["stats"]["published"] == 0


def test_dashboard_step7_with_catalogue_publish_shows_published(monkeypatch):
    out = _dashboard_with_published(
        monkeypatch,
        [_summary("j1", "births.pdf", pipeline_step=7, grouping_status="saved")],
        published_job_ids={"j1"},
    )
    assert len(out["rows"]) == 1
    assert out["rows"][0]["status_key"] == "published"
    assert out["stats"]["published"] == 1


def test_dashboard_step6_stays_harmonisation_even_if_groups_exist(monkeypatch):
    """Metadata Save drafts must not force Published on the Dashboard."""
    out = _dashboard_with_published(
        monkeypatch,
        [_summary("j1", "births.pdf", pipeline_step=6, grouping_status="saved")],
        published_job_ids={"j1"},  # should not matter until step >= 7
    )
    assert out["rows"][0]["status_key"] == "harmonisation_review"
    assert out["stats"]["published"] == 0


def test_release_publish_flips_flag_and_sets_step_7(monkeypatch):
    import app.api.routes.catalogue_publish as pub

    calls = {"mark": None, "step": None}

    @contextmanager
    def _scope():
        yield MagicMock()

    monkeypatch.setattr(pub, "session_scope", _scope)
    monkeypatch.setattr(
        pub.pdf_jobs_repo,
        "get_job",
        lambda session, job_id: {"job_id": job_id, "user_email": "a@b.c"},
    )
    monkeypatch.setattr(
        pub.pdf_jobs_repo,
        "get_job_metadata_id_list",
        lambda session, job_id, email: ["META-FROM-JOB"],
    )

    def _set_step(session, job_id, step):
        calls["step"] = (job_id, step)

    monkeypatch.setattr(pub.pdf_jobs_repo, "set_pipeline_step", _set_step)

    def _mark(session, ids, user_email=None):
        calls["mark"] = (list(ids), user_email)
        return list(ids)

    monkeypatch.setattr(
        "app.db.repositories.catalogue.mark_catalogue_published", _mark
    )

    user = SimpleNamespace(email="a@b.c", organisation_id=uuid.uuid4())
    out = asyncio.run(
        pub.release_publish(
            metadata_ids_json='["META-A"]',
            pdf_job_id="job-1",
            user=user,
        )
    )
    assert out["pipeline_step"] == 7
    assert set(out["metadata_ids"]) == {"META-A", "META-FROM-JOB"}
    assert calls["step"] == ("job-1", 7)
    assert calls["mark"][1] == "a@b.c"
    assert set(calls["mark"][0]) == {"META-A", "META-FROM-JOB"}


def test_groups_fully_catalogue_published_requires_all():
    session = MagicMock()
    published_rows = MagicMock()
    published_rows.fetchall.return_value = [("A",)]
    session.execute.return_value = published_rows
    assert not catalogue_repo.groups_fully_catalogue_published(session, ["A", "B"])
    published_rows.fetchall.return_value = [("A",), ("B",)]
    assert catalogue_repo.groups_fully_catalogue_published(session, ["A", "B"])


def test_job_is_dashboard_published_step_and_legacy(monkeypatch):
    session = MagicMock()
    monkeypatch.setattr(
        "app.db.repositories.pdf_jobs.get_job_metadata_id_list",
        lambda s, j, e: ["META-1"],
    )
    monkeypatch.setattr(
        catalogue_repo,
        "groups_fully_catalogue_published",
        lambda s, ids: ids == ["META-1"],
    )
    assert catalogue_repo.job_is_dashboard_published(session, "j", "u", 7)
    assert not catalogue_repo.job_is_dashboard_published(session, "j", "u", 6)
    assert catalogue_repo.job_is_dashboard_published(session, "j", "u", None)


def test_list_dashboard_published_without_definition_fill(monkeypatch):
    from app.services.catalogue import dashboard as cat_dash

    row = {
        "metadata_id": "G1",
        "title": "Release",
        "catalogue_product": None,
        "product": None,
        "data_source": None,
        "metadata_excel": "book.xlsx",
        "classifications": {"Col": [{"code": "", "value": "x", "definition": ""}]},
        "last_updated_date": None,
        "user_email": "a@b.c",
        "catalogue_published": True,
        "dataset_count": 1,
    }
    result = MagicMock()
    result.mappings.return_value = [row]
    session = MagicMock()
    session.execute.return_value = result
    out = cat_dash.list_dashboard(session, "a@b.c")
    assert out["rows"][0]["status_key"] == "published"


def test_dashboard_dedupes_catalogue_row_when_job_covers_metadata(monkeypatch):
    meta_id = "META-XLSX"
    out = _dashboard_with_published(
        monkeypatch,
        [_summary("j1", "book.xlsx", pipeline_step=7, grouping_status="saved")],
        published_job_ids={"j1"},
        job_metadata_ids={"j1": [meta_id]},
        catalogue_rows=[
            {
                "id": meta_id,
                "kind": "catalogue_group",
                "metadata_id": meta_id,
                "name": "book.xlsx",
                "source": "XLSX",
                "status_key": "published",
                "product": "—",
                "readiness_pct": 100,
                "status": "Published",
                "action": "View",
                "href": "/catalogue",
            }
        ],
    )
    assert len(out["rows"]) == 1
    assert out["rows"][0]["job_id"] == "j1"
    assert out["stats"]["published"] == 1
