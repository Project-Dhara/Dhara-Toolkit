"""Matching working-set identity for ``nco_2015_codes``.

Skip-reload is allowed only when the shared DB working set still matches the
requested catalogue. Identity is stored in ``nco_match_working_set``.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable
from urllib.parse import urlparse

# Matching reads these columns from nco_2015_codes. qp_nos_reference is stored
# but is not a matching input, so it is excluded from the identity hash.
MATCHING_FIELDS = (
    "nco_code",
    "occupation_title",
    "division_code",
    "division_title",
    "subdivision_code",
    "subdivision_title",
    "group_code",
    "group_title",
    "family_code",
    "family_title",
)


def normalize_matching_field(value: Any) -> str:
    if value is None:
        return ""
    return str(value).strip()


def matching_content_hash(rows: Iterable[Any] | None) -> str:
    """Deterministic SHA-256 of loaded working-set rows."""
    normalized = []
    for row in rows or []:
        if isinstance(row, dict):
            item = {field: normalize_matching_field(row.get(field)) for field in MATCHING_FIELDS}
        else:
            item = {
                field: normalize_matching_field(row[idx] if idx < len(row) else None)
                for idx, field in enumerate(MATCHING_FIELDS)
            }
        normalized.append(item)
    normalized.sort(key=lambda item: tuple(item[field] for field in MATCHING_FIELDS))
    payload = json.dumps(normalized, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def normalized_db_identity() -> tuple[str, str]:
    """Host + database name only. Never include credentials."""
    raw = ""
    try:
        from app.core.config import get_settings

        raw = str(get_settings().database_url or "")
    except Exception:
        raw = ""
    if not raw:
        import os

        raw = str(os.environ.get("DATABASE_URL") or "")
    parsed = urlparse(raw.replace("postgresql+psycopg2://", "postgresql://").replace(
        "postgresql+psycopg://", "postgresql://"
    ))
    host = str(parsed.hostname or "").strip().lower()
    name = str(parsed.path or "").lstrip("/").split("?")[0].strip()
    return host, name


def _table_ready(conn) -> bool:
    """Probe the identity table without aborting the caller's transaction."""
    try:
        with conn.cursor() as cur:
            cur.execute("SAVEPOINT nco_ws_ready")
            try:
                cur.execute("SELECT 1 FROM nco_match_working_set LIMIT 1")
                cur.fetchone()
                cur.execute("RELEASE SAVEPOINT nco_ws_ready")
                return True
            except Exception:
                cur.execute("ROLLBACK TO SAVEPOINT nco_ws_ready")
                return False
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False


def clear_working_set_identity(conn) -> None:
    if not _table_ready(conn):
        return
    with conn.cursor() as cur:
        cur.execute("DELETE FROM nco_match_working_set")


def read_working_set_identity(conn) -> dict | None:
    if not _table_ready(conn):
        return None
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT standard_id, content_hash, config_key, row_count, db_host, db_name
              FROM nco_match_working_set
             WHERE id = 1
            """
        )
        row = cur.fetchone()
    if not row:
        return None
    if isinstance(row, dict):
        return dict(row)
    return {
        "standard_id": row[0],
        "content_hash": row[1],
        "config_key": row[2],
        "row_count": row[3],
        "db_host": row[4],
        "db_name": row[5],
    }


def read_loaded_matching_rows(conn) -> list[dict]:
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT nco_code, occupation_title, division_code, division_title,
                   subdivision_code, subdivision_title, group_code, group_title,
                   family_code, family_title
              FROM nco_2015_codes
            """
        )
        cols = [d[0] for d in cur.description]
        return [dict(zip(cols, row)) for row in cur.fetchall()]


def write_working_set_identity(
    conn,
    *,
    standard_id: int,
    content_hash: str,
    config_key: str,
    row_count: int,
) -> None:
    host, name = normalized_db_identity()
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO nco_match_working_set (
                id, standard_id, content_hash, config_key, row_count, db_host, db_name, updated_at
            ) VALUES (1, %s, %s, %s, %s, %s, %s, NOW())
            ON CONFLICT (id) DO UPDATE SET
                standard_id = EXCLUDED.standard_id,
                content_hash = EXCLUDED.content_hash,
                config_key = EXCLUDED.config_key,
                row_count = EXCLUDED.row_count,
                db_host = EXCLUDED.db_host,
                db_name = EXCLUDED.db_name,
                updated_at = NOW()
            """,
            (int(standard_id), content_hash, config_key, int(row_count), host, name),
        )


def working_set_matches(conn, *, standard_id: int, config_key: str | None) -> bool:
    identity = read_working_set_identity(conn)
    if not identity:
        return False
    host, name = normalized_db_identity()
    if int(identity.get("standard_id") or 0) != int(standard_id):
        return False
    if str(identity.get("config_key") or "") != str(config_key or ""):
        return False
    if str(identity.get("db_host") or "") != host or str(identity.get("db_name") or "") != name:
        return False
    with conn.cursor() as cur:
        cur.execute("SELECT COUNT(*) FROM nco_2015_codes")
        count_row = cur.fetchone()
        count = count_row[0] if not isinstance(count_row, dict) else list(count_row.values())[0]
    if int(count or 0) != int(identity.get("row_count") or -1):
        return False
    live_hash = matching_content_hash(read_loaded_matching_rows(conn))
    return live_hash == str(identity.get("content_hash") or "")
