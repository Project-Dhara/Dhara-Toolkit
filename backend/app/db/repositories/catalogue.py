"""Catalogue read/query helpers (SQLAlchemy Session)."""
from __future__ import annotations

import json
import re
import uuid
from typing import Any

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.catalogue.summary import catalogue_display_summary

_MAX_PAGE = 500
_DEFAULT_PAGE = 100
_SAFE_COLUMN = re.compile(r"^[A-Za-z0-9 _.\-/()]{1,120}$")

_DATASET_SELECT = """
    SELECT
      d.dataset_id,
      d.title,
      d.short_description,
      d.long_description,
      d.geography,
      d.frequency,
      d.time_period,
      d.data_source,
      d.classifications,
      d.category,
      d.metadata_id,
      m.sector,
      m.theme,
      m.catalogue_product,
      m.nmds_concepts,
      m.last_updated_date,
      (SELECT COUNT(*)::int FROM dataset_rows r WHERE r.dataset_id = d.dataset_id) AS row_count
    FROM datasets d
    LEFT JOIN metadata_groups m ON m.metadata_id = d.metadata_id
"""

_GROUP_SELECT = """
    SELECT
      m.metadata_id,
      m.title,
      m.description,
      m.product,
      m.category,
      m.geography,
      m.frequency,
      m.time_period,
      m.data_source,
      m.classifications,
      m.sector,
      m.theme,
      m.catalogue_product,
      m.nmds_concepts,
      m.last_updated_date
    FROM metadata_groups m
"""


def _nmds_concepts_as_list(raw: Any) -> list:
    if not raw:
        return []
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return []
    if isinstance(raw, dict) and "concepts" in raw and isinstance(
        raw.get("concepts"), (list, dict)
    ):
        return _nmds_concepts_as_list(raw.get("concepts"))
    if isinstance(raw, dict):
        return [
            {"item_no": "", "concept": k, "code": "", "details": v or ""}
            for k, v in raw.items()
            if k != "standard" and str(v or "").strip()
        ]
    out = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        details = row.get("details") or ""
        if not str(details).strip():
            continue
        out.append(
            {
                "item_no": row.get("item_no") or "",
                "concept": row.get("concept") or "",
                "code": row.get("code") or "",
                "details": details,
            }
        )
    return out


def _metadata_standard_from_concepts(raw: Any):
    if isinstance(raw, str):
        try:
            raw = json.loads(raw)
        except json.JSONDecodeError:
            return None
    if isinstance(raw, dict) and raw.get("standard"):
        return raw.get("standard")
    return None


def _shape_dataset_row(row: dict) -> dict:
    cls = row.get("classifications") or {}
    if isinstance(cls, str):
        try:
            cls = json.loads(cls)
        except json.JSONDecodeError:
            cls = {}
    facets = list(cls.keys()) if isinstance(cls, dict) else []
    title = row.get("title") or row["dataset_id"]
    geo = row.get("geography") or "—"
    freq = row.get("frequency") or "—"
    source = row.get("data_source") or "—"
    summary = (
        (row.get("long_description") or row.get("short_description") or "").strip()
        or title
    )
    tags: list[str] = []
    for x in (
        row.get("theme"),
        row.get("catalogue_product"),
        row.get("sector"),
        row.get("category"),
        geo,
    ):
        if x and str(x).strip() and str(x) not in tags:
            tags.append(str(x).strip())
    for f in facets:
        if f not in tags:
            tags.append(f)
    keywords = " ".join(
        str(x)
        for x in [
            row["dataset_id"],
            title,
            geo,
            freq,
            source,
            row.get("theme"),
            row.get("catalogue_product"),
            *facets,
        ]
        if x
    ).lower()
    nmds = _nmds_concepts_as_list(row.get("nmds_concepts"))
    return {
        "id": row["dataset_id"],
        "title": title,
        "rows": str(row.get("row_count") or 0),
        "row_count": int(row.get("row_count") or 0),
        "geo": geo,
        "freq": freq,
        "source": source,
        "access": "Public",
        "summary": summary,
        "short_description": row.get("short_description") or "",
        "long_description": row.get("long_description") or "",
        "nmds_concepts": nmds,
        "metadata_standard": _metadata_standard_from_concepts(row.get("nmds_concepts")),
        "keywords": keywords,
        "facets": facets,
        "tags": tags[:16],
        "theme": row.get("theme"),
        "product": row.get("catalogue_product"),
        "category": row.get("category"),
        "time_period": row.get("time_period"),
        "metadata_id": row.get("metadata_id"),
        "sector": row.get("sector"),
        "last_updated": str(row.get("last_updated_date") or "") or None,
        "classifications": cls if isinstance(cls, dict) else {},
    }


def _shape_group_row(row: dict, tables: list) -> dict:
    cls = row.get("classifications") or {}
    if isinstance(cls, str):
        try:
            cls = json.loads(cls)
        except json.JSONDecodeError:
            cls = {}
    if not isinstance(cls, dict):
        cls = {}
    facets = list(cls.keys())
    title = (row.get("title") or row["metadata_id"] or "").strip() or row["metadata_id"]
    geo = row.get("geography") or "—"
    freq = row.get("frequency") or "—"
    source = row.get("data_source") or "—"
    # Prefer a crisp blurb from metadata + tables; reject dumped/OCR gibberish.
    summary = catalogue_display_summary(row, tables) or title
    table_count = len(tables)
    row_count = sum(int(t.get("row_count") or 0) for t in tables)
    tags: list[str] = []
    for x in (
        row.get("theme"),
        row.get("catalogue_product") or row.get("product"),
        row.get("sector"),
        row.get("category"),
        geo,
    ):
        if x and str(x).strip() and str(x) not in tags:
            tags.append(str(x).strip())
    for f in facets:
        if f not in tags:
            tags.append(f)
    keywords = " ".join(
        str(x)
        for x in [
            row["metadata_id"],
            title,
            geo,
            freq,
            source,
            row.get("theme"),
            row.get("catalogue_product"),
            *facets,
            *(t.get("title") for t in tables),
            *(t.get("dataset_id") or t.get("id") for t in tables),
        ]
        if x
    ).lower()
    nmds = _nmds_concepts_as_list(row.get("nmds_concepts"))
    return {
        "id": row["metadata_id"],
        "kind": "group",
        "metadata_id": row["metadata_id"],
        "title": title,
        "rows": str(row_count),
        "row_count": row_count,
        "table_count": table_count,
        "tables": tables,
        "geo": geo,
        "freq": freq,
        "source": source,
        "access": "Public",
        "summary": summary,
        "short_description": row.get("description") or "",
        "long_description": row.get("description") or "",
        "nmds_concepts": nmds,
        "metadata_standard": _metadata_standard_from_concepts(row.get("nmds_concepts")),
        "keywords": keywords,
        "facets": facets,
        "tags": tags[:16],
        "theme": row.get("theme"),
        "product": row.get("catalogue_product") or row.get("product"),
        "category": row.get("category"),
        "time_period": row.get("time_period"),
        "sector": row.get("sector"),
        "last_updated": str(row.get("last_updated_date") or "") or None,
        "classifications": cls,
    }


def _mappings(result) -> list[dict]:
    return [dict(r) for r in result.mappings().all()]


def list_catalogue_datasets(
    session: Session, *, organisation_id: uuid.UUID | str | None = None
) -> list[dict]:
    """Published catalogue datasets only (draft Metadata Saves are omitted)."""
    published_clause = "COALESCE(m.catalogue_published, false) = true"
    if organisation_id is not None:
        rows = _mappings(
            session.execute(
                text(
                    _DATASET_SELECT
                    + f"""
                WHERE ({published_clause})
                  AND (d.organisation_id = :org_id OR d.organisation_id IS NULL)
                ORDER BY m.last_updated_date DESC NULLS LAST, d.dataset_id DESC
                """
                ),
                {"org_id": str(organisation_id)},
            )
        )
    else:
        rows = _mappings(
            session.execute(
                text(
                    _DATASET_SELECT
                    + f"""
                WHERE {published_clause}
                ORDER BY m.last_updated_date DESC NULLS LAST, d.dataset_id DESC
                """
                )
            )
        )
    return [_shape_dataset_row(row) for row in rows]


def _tables_for_group(session: Session, metadata_id: str) -> list:
    rows = _mappings(
        session.execute(
            text(
                """
                SELECT
                  d.dataset_id,
                  d.unique_dataset_id,
                  d.title,
                  d.table_id,
                  (SELECT COUNT(*)::int FROM dataset_rows r
                    WHERE r.dataset_id = d.dataset_id) AS row_count
                FROM datasets d
                WHERE d.metadata_id = :mid
                ORDER BY d.title ASC NULLS LAST, d.dataset_id ASC
                """
            ),
            {"mid": metadata_id},
        )
    )
    out = []
    for r in rows:
        raw_ds = str(r.get("dataset_id") or "").strip()
        # Prefer human-readable ids when older PDF publishes stored a UUID PK.
        display_id = raw_ds
        for cand in (r.get("unique_dataset_id"), r.get("table_id"), r.get("dataset_id")):
            s = str(cand or "").strip()
            if not s:
                continue
            if re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                s,
            ):
                continue
            display_id = s
            break
        out.append(
            {
                "id": display_id or raw_ds,
                "dataset_id": display_id or raw_ds,
                "title": r.get("title") or display_id or raw_ds,
                "table_id": str(r.get("table_id") or display_id or raw_ds),
                "row_count": int(r.get("row_count") or 0),
            }
        )
    return out


def _tables_for_groups(
    session: Session, metadata_ids: list[str]
) -> dict[str, list]:
    """Load tables + row counts for many groups in two queries (not N+1)."""
    if not metadata_ids:
        return {}
    rows = _mappings(
        session.execute(
            text(
                """
                SELECT
                  d.metadata_id,
                  d.dataset_id,
                  d.unique_dataset_id,
                  d.title,
                  d.table_id,
                  COALESCE(c.row_count, 0)::int AS row_count
                FROM datasets d
                LEFT JOIN (
                  SELECT r.dataset_id, COUNT(*)::int AS row_count
                  FROM dataset_rows r
                  INNER JOIN datasets d2 ON d2.dataset_id = r.dataset_id
                  WHERE d2.metadata_id = ANY(:mids)
                  GROUP BY r.dataset_id
                ) c ON c.dataset_id = d.dataset_id
                WHERE d.metadata_id = ANY(:mids)
                ORDER BY d.metadata_id ASC, d.title ASC NULLS LAST, d.dataset_id ASC
                """
            ),
            {"mids": list(metadata_ids)},
        )
    )
    by_group: dict[str, list] = {mid: [] for mid in metadata_ids}
    for r in rows:
        mid = str(r.get("metadata_id") or "").strip()
        if not mid:
            continue
        raw_ds = str(r.get("dataset_id") or "").strip()
        display_id = raw_ds
        for cand in (r.get("unique_dataset_id"), r.get("table_id"), r.get("dataset_id")):
            s = str(cand or "").strip()
            if not s:
                continue
            if re.fullmatch(
                r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
                s,
            ):
                continue
            display_id = s
            break
        by_group.setdefault(mid, []).append(
            {
                "id": display_id or raw_ds,
                "dataset_id": display_id or raw_ds,
                "title": r.get("title") or display_id or raw_ds,
                "table_id": str(r.get("table_id") or display_id or raw_ds),
                "row_count": int(r.get("row_count") or 0),
            }
        )
    return by_group


def list_catalogue_groups(
    session: Session, *, organisation_id: uuid.UUID | str | None = None
) -> list[dict]:
    """Published catalogue groups only (hidden until Console Publish)."""
    published_clause = "COALESCE(m.catalogue_published, false) = true"
    if organisation_id is not None:
        groups = _mappings(
            session.execute(
                text(
                    _GROUP_SELECT
                    + f"""
                WHERE ({published_clause})
                  AND (m.organisation_id = :org_id OR m.organisation_id IS NULL)
                ORDER BY m.last_updated_date DESC NULLS LAST, m.metadata_id DESC
                """
                ),
                {"org_id": str(organisation_id)},
            )
        )
    else:
        groups = _mappings(
            session.execute(
                text(
                    _GROUP_SELECT
                    + f"""
                WHERE {published_clause}
                ORDER BY m.last_updated_date DESC NULLS LAST, m.metadata_id DESC
                """
                )
            )
        )
    mids = [str(g["metadata_id"]) for g in groups if g.get("metadata_id")]
    tables_by_group = _tables_for_groups(session, mids)
    shaped = [
        _shape_group_row(g, tables_by_group.get(str(g["metadata_id"]), []))
        for g in groups
    ]
    # Hide orphan releases left behind after republish / unlink (0 datasets).
    return [g for g in shaped if int(g.get("table_count") or 0) > 0]


def get_catalogue_group(
    session: Session,
    metadata_id: str,
    *,
    organisation_id: uuid.UUID | str | None = None,
):
    mid = (metadata_id or "").strip()
    if not mid:
        return None
    if organisation_id is not None:
        row = session.execute(
            text(
                _GROUP_SELECT
                + """
                WHERE m.metadata_id = :mid
                  AND (m.organisation_id = :org_id OR m.organisation_id IS NULL)
                """
            ),
            {"mid": mid, "org_id": str(organisation_id)},
        ).mappings().first()
    else:
        row = session.execute(
            text(_GROUP_SELECT + " WHERE m.metadata_id = :mid"),
            {"mid": mid},
        ).mappings().first()
    if not row:
        return None
    return _shape_group_row(dict(row), _tables_for_group(session, mid))


def search_catalogue_datasets(
    session: Session,
    *,
    q: str | None = None,
    metadata_id: str | None = None,
    limit: int = 50,
    offset: int = 0,
    organisation_id: uuid.UUID | str | None = None,
):
    limit = max(1, min(int(limit or 50), _MAX_PAGE))
    offset = max(0, int(offset or 0))
    datasets = list_catalogue_datasets(session, organisation_id=organisation_id)
    if metadata_id:
        mid = str(metadata_id).strip()
        datasets = [d for d in datasets if (d.get("metadata_id") or "") == mid]
    if q and str(q).strip():
        needle = str(q).strip().lower()
        datasets = [
            d
            for d in datasets
            if needle in (d.get("keywords") or "")
            or needle in (d.get("summary") or "").lower()
            or needle in (d.get("title") or "").lower()
            or needle in (d.get("id") or "").lower()
        ]
    total = len(datasets)
    page = datasets[offset : offset + limit]
    return {
        "total": total,
        "limit": limit,
        "offset": offset,
        "datasets": page,
    }


def get_catalogue_dataset(
    session: Session,
    dataset_id: str,
    *,
    organisation_id: uuid.UUID | str | None = None,
    published_only: bool = True,
):
    """Fetch one dataset. Defaults to Catalogue-visible rows only (Access/MCP)."""
    ds_id = (dataset_id or "").strip()
    if not ds_id:
        return None
    published_clause = (
        " AND COALESCE(m.catalogue_published, false) = true" if published_only else ""
    )
    if organisation_id is not None:
        row = session.execute(
            text(
                _DATASET_SELECT
                + f"""
                WHERE d.dataset_id = :ds_id
                  AND (d.organisation_id = :org_id OR d.organisation_id IS NULL)
                  {published_clause}
                """
            ),
            {"ds_id": ds_id, "org_id": str(organisation_id)},
        ).mappings().first()
    else:
        row = session.execute(
            text(
                _DATASET_SELECT
                + f" WHERE d.dataset_id = :ds_id{published_clause}"
            ),
            {"ds_id": ds_id},
        ).mappings().first()
    if not row:
        return None
    return _shape_dataset_row(dict(row))


def _clamp_page(limit, offset):
    limit = max(1, min(int(limit if limit is not None else _DEFAULT_PAGE), _MAX_PAGE))
    offset = max(0, int(offset or 0))
    return limit, offset


def _validate_column(column: str | None):
    if column is None or not str(column).strip():
        return None
    col = str(column).strip()
    if not _SAFE_COLUMN.match(col):
        raise ValueError(
            "Invalid column name. Use letters, numbers, spaces, and ._-()/ only."
        )
    return col


def query_dataset_rows(
    session: Session,
    dataset_id: str,
    *,
    limit: int = 100,
    offset: int = 0,
    column: str | None = None,
    equals: str | None = None,
    contains: str | None = None,
    organisation_id: uuid.UUID | str | None = None,
):
    ds_id = (dataset_id or "").strip()
    if not ds_id:
        raise ValueError("dataset_id is required")
    meta = get_catalogue_dataset(
        session, ds_id, organisation_id=organisation_id
    )
    if not meta:
        return None

    limit, offset = _clamp_page(limit, offset)
    col = _validate_column(column)
    if (equals is not None or contains is not None) and not col:
        raise ValueError("column is required when using equals or contains")

    where = ["dataset_id = :ds_id"]
    params: dict[str, Any] = {"ds_id": ds_id, "limit": limit, "offset": offset}
    if col and equals is not None:
        where.append("row_data ->> :col = :equals")
        params["col"] = col
        params["equals"] = str(equals)
    elif col and contains is not None:
        where.append("row_data ->> :col ILIKE :contains")
        params["col"] = col
        params["contains"] = f"%{contains}%"

    where_sql = " AND ".join(where)
    total = int(
        session.execute(
            text(f"SELECT COUNT(*)::int AS n FROM dataset_rows WHERE {where_sql}"),
            params,
        ).scalar_one()
    )
    fetched = _mappings(
        session.execute(
            text(
                f"""
                SELECT sl_no, row_index, row_data
                FROM dataset_rows
                WHERE {where_sql}
                ORDER BY row_index ASC NULLS LAST, id ASC
                LIMIT :limit OFFSET :offset
                """
            ),
            params,
        )
    )

    from app.services.catalogue.row_storage import (
        data_keys,
        is_pos_key,
        public_row_view,
    )

    # Prefer ordered leaf names from columns_schema when present.
    schema_names: list[str] = []
    raw_schema = meta.get("columns_schema")
    if raw_schema:
        try:
            from app.services.catalogue.group_export import (
                _leaf_names_from_schema_columns,
                _schema_column_objects,
            )

            schema_names = _leaf_names_from_schema_columns(
                _schema_column_objects(raw_schema)
            )
        except Exception:
            schema_names = []

    if col and not is_pos_key(col) and schema_names:
        # Duplicated leaf names are not filterable via row_data ->> name.
        if schema_names.count(col) > 1:
            raise ValueError(
                f"Column {col!r} is repeated in this table; filter by a unique "
                "column name or a positional key such as __i0."
            )

    rows = []
    columns: list[str] = []
    seen: set[str] = set()
    for r in fetched:
        data = r.get("row_data") or {}
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except json.JSONDecodeError:
                data = {"value": data}
        if not isinstance(data, dict):
            data = {"value": data}
        view = public_row_view(data, schema_names or None)
        for k in data_keys(view) if isinstance(view, dict) else []:
            if k == "cells":
                continue
            if k not in seen:
                seen.add(k)
                columns.append(k)
        if schema_names and "cells" not in seen:
            # Expose schema order once for clients that need full width.
            pass
        rows.append(
            {
                "sl_no": r.get("sl_no"),
                "row_index": r.get("row_index"),
                "data": view,
            }
        )
    if schema_names:
        columns = list(schema_names)

    return {
        "dataset_id": ds_id,
        "title": meta.get("title"),
        "total": total,
        "limit": limit,
        "offset": offset,
        "columns": columns,
        "rows": rows,
        "filter": {
            "column": col,
            "equals": equals,
            "contains": contains,
        }
        if col
        else None,
    }


def tag_publish_organisation(
    session: Session,
    *,
    metadata_id: str,
    organisation_id: uuid.UUID | str,
) -> None:
    """Set organisation_id on a newly published group and its datasets."""
    org = str(organisation_id)
    session.execute(
        text(
            """
            UPDATE metadata_groups
               SET organisation_id = CAST(:org AS uuid)
             WHERE metadata_id = :mid
               AND organisation_id IS NULL
            """
        ),
        {"org": org, "mid": metadata_id},
    )
    session.execute(
        text(
            """
            UPDATE datasets
               SET organisation_id = CAST(:org AS uuid)
             WHERE metadata_id = :mid
               AND organisation_id IS NULL
            """
        ),
        {"org": org, "mid": metadata_id},
    )
    session.flush()


def mark_catalogue_published(
    session: Session,
    metadata_ids: list[str],
    *,
    user_email: str | None = None,
) -> list[str]:
    """Flip draft groups to Catalogue-visible. Returns ids that were updated."""
    ids = [str(m).strip() for m in (metadata_ids or []) if str(m or "").strip()]
    if not ids:
        return []
    params: dict[str, Any] = {"ids": ids}
    owner_clause = ""
    if user_email:
        owner_clause = " AND user_email = :email"
        params["email"] = user_email
    result = session.execute(
        text(
            f"""
            UPDATE metadata_groups
               SET catalogue_published = true
             WHERE metadata_id = ANY(:ids)
               {owner_clause}
         RETURNING metadata_id
            """
        ),
        params,
    )
    session.flush()
    return [str(r[0]) for r in result.fetchall()]


def metadata_ids_catalogue_published(
    session: Session, metadata_ids: list[str]
) -> set[str]:
    """Return the subset of metadata_ids that are Catalogue-visible."""
    ids = [str(m).strip() for m in (metadata_ids or []) if str(m or "").strip()]
    if not ids:
        return set()
    rows = session.execute(
        text(
            """
            SELECT metadata_id FROM metadata_groups
             WHERE metadata_id = ANY(:ids)
               AND COALESCE(catalogue_published, false) = true
            """
        ),
        {"ids": ids},
    ).fetchall()
    return {str(r[0]) for r in rows}


def groups_fully_catalogue_published(
    session: Session, metadata_ids: list[str]
) -> bool:
    """True when every id is Catalogue-visible (non-empty list required)."""
    ids = [str(m).strip() for m in (metadata_ids or []) if str(m or "").strip()]
    unique = list(dict.fromkeys(ids))
    if not unique:
        return False
    published = metadata_ids_catalogue_published(session, unique)
    return len(published) == len(unique)


def job_is_dashboard_published(
    session: Session,
    job_id: str,
    user_email: str,
    pipeline_step: int | None,
) -> bool:
    """Upload job row counts as Dashboard Published (PDF/XLSX/CSV).

    Requires every linked group ``catalogue_published``, plus pipeline_step >= 7
    or legacy jobs with no stored step but all groups already published.
    """
    from app.db.repositories import pdf_jobs as pdf_jobs_repo

    ids = pdf_jobs_repo.get_job_metadata_id_list(session, job_id, user_email)
    if not groups_fully_catalogue_published(session, ids):
        return False
    if pipeline_step is not None:
        try:
            step = int(pipeline_step)
        except (TypeError, ValueError):
            step = None
    else:
        step = None
    if step is not None and step >= 7:
        return True
    if step is None:
        return True
    return False


def job_has_catalogue_published(
    session: Session, job_id: str, user_email: str
) -> bool:
    """True when every linked metadata group is Catalogue-visible."""
    from app.db.repositories import pdf_jobs as pdf_jobs_repo

    ids = pdf_jobs_repo.get_job_metadata_id_list(session, job_id, user_email)
    return groups_fully_catalogue_published(session, ids)
