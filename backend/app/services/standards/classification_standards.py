"""Classification standards stored in Postgres (uploads + bundled NCO/NIC).

Matching reads the active working set from ``nco_2015_codes``. Selecting a
standard replaces that table and loads parent-linked hierarchy nodes for the
generic hierarchy engine. Validation reports are persisted on the standard.
"""
from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import re
from typing import Any, Optional

import psycopg2.extras

from app.services.classification.hierarchy_engine import (
    HierarchyNode,
    derive_nco_nodes_from_leaves,
)
from app.services.classification.import_validation import validate_import
from app.services.classification.standard_config import (
    NCO_2015,
    NIC_2008,
    NIC_2025,
    StandardHierarchyConfig,
    all_bundled_configs,
    config_for_standard_name,
    get_config,
)

# Leaf column aliases accepted by the parser (codes always strings).
# NIC-native Sub_Class_* takes precedence when present (see parse_concordance_csv).
_LEAF_CODE_COLUMNS_NIC = (
    "Sub_Class_Code",
    "NIC_2008_Code",
    "NIC_2025_Code",
)
_LEAF_TITLE_COLUMNS_NIC = (
    "Sub_Class_Title",
    "Industry_Title",
    "Occupation_Title",
    "Title",
)
_LEAF_CODE_COLUMNS = (
    "NCO_2015_Code",
    "NIC_2008_Code",
    "NIC_2025_Code",
    "Sub_Class_Code",
    "Code",
)
_LEAF_TITLE_COLUMNS = (
    "Occupation_Title",
    "Industry_Title",
    "Sub_Class_Title",
    "Title",
)

# Writer audit (skip-reload). Production writers of nco_2015_codes and
# classification_standard_codes all live in this module:
# - _reload_active_into_nco_table: DELETE/INSERT nco_2015_codes, then identity
# - create_standard: INSERT classification_standard_codes; reload if selected
# - replace_standard_content: DELETE/INSERT classification_standard_codes
# - delete_standard: DELETE FROM nco_2015_codes when the selected standard is removed
# - _ensure_one_bundled: replace_standard_content or create_standard
# app.db.repositories.standards is unused by API routes. Enrichment-alias tables
# are not working-set rows; keep their current invalidation behavior.
BUNDLED_NCO_STANDARD_NAME = "NCO 2015"
_BACKEND_DIR = os.path.dirname(
    os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
)
_DATA_DIR = os.path.join(_BACKEND_DIR, "data")
_DEFAULT_CSV_CANDIDATES = (
    os.path.join(_DATA_DIR, "nco_2015_concordance.csv"),
    os.path.join(os.path.dirname(_BACKEND_DIR), "nco_2015_concordance.csv"),
)


def _clear_matching_cache():
    try:
        from app.services.classification import nco_matching as _nco

        _nco.clear_codes_cache()
    except Exception:
        pass


def _set_active_config_from_standard(row: dict | None) -> None:
    try:
        from app.services.classification import nco_matching as _nco

        key = None
        if row:
            key = row.get("config_key") or config_for_standard_name(row.get("name"))
            if hasattr(key, "id"):
                key = key.id
        _nco.set_active_config_key(key)
    except Exception:
        pass


def _field_get(row: dict, *names: str) -> Any:
    for name in names:
        if name in row and row.get(name) not in (None, ""):
            return row.get(name)
    for name in names:
        if name in row:
            return row.get(name)
    return None


def parse_concordance_csv(content: bytes | str) -> list[tuple]:
    """Parse a classification CSV into insert tuples for nco_2015_codes shape.

    NIC-native headers (Section / Division / Group / Class / Sub_Class) take
    precedence and map into NCO-shaped storage slots. Codes stay strings;
    null/NaN never become the literals ``None`` / ``nan``.
    """
    from app.services.classification.code_text import raw_code_text, raw_title_text

    if isinstance(content, bytes):
        text = content.decode("utf-8-sig")
    else:
        text = content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    fields = {(f or "").strip() for f in reader.fieldnames}
    nic_native = "Section_Code" in fields and "Sub_Class_Code" in fields
    if nic_native:
        code_col = next((c for c in _LEAF_CODE_COLUMNS_NIC if c in fields), None)
        title_col = next((c for c in _LEAF_TITLE_COLUMNS_NIC if c in fields), None)
    else:
        code_col = next((c for c in _LEAF_CODE_COLUMNS if c in fields), None)
        title_col = next((c for c in _LEAF_TITLE_COLUMNS if c in fields), None)
    if not code_col or not title_col:
        raise ValueError(
            "CSV is missing required leaf columns. Expected a code column "
            f"({', '.join(_LEAF_CODE_COLUMNS)}) and a title column "
            f"({', '.join(_LEAF_TITLE_COLUMNS)})."
        )
    rows = []
    for r in reader:
        code = raw_code_text(r.get(code_col))
        title = raw_title_text(r.get(title_col))
        if not code or not title:
            continue
        if nic_native:
            # Storage slots: division=section, subdivision=division, family=class.
            div_code = raw_code_text(_field_get(r, "Section_Code")) or ""
            div_title = raw_title_text(_field_get(r, "Section_Title")) or ""
            sub_code = raw_code_text(_field_get(r, "Division_Code")) or ""
            sub_title = raw_title_text(_field_get(r, "Division_Title")) or ""
            fam_code = raw_code_text(_field_get(r, "Class_Code")) or ""
            fam_title = raw_title_text(_field_get(r, "Class_Title")) or ""
        else:
            div_code = raw_code_text(_field_get(r, "Division_Code")) or ""
            div_title = raw_title_text(_field_get(r, "Division_Title")) or ""
            sub_code = raw_code_text(_field_get(r, "SubDivision_Code")) or ""
            sub_title = raw_title_text(_field_get(r, "SubDivision_Title")) or ""
            fam_code = raw_code_text(_field_get(r, "Family_Code", "Class_Code")) or ""
            fam_title = raw_title_text(_field_get(r, "Family_Title", "Class_Title")) or ""
        grp_code = raw_code_text(_field_get(r, "Group_Code")) or ""
        grp_title = raw_title_text(_field_get(r, "Group_Title")) or ""
        qp = raw_title_text(_field_get(r, "QP_NOS_Reference")) or ""
        rows.append((
            code,
            title,
            div_code,
            div_title,
            sub_code,
            sub_title,
            grp_code,
            grp_title,
            fam_code,
            fam_title,
            qp,
        ))
    if not rows:
        raise ValueError("CSV has no usable leaf rows (need code and title)")
    return rows


def _slugify_name(name: str) -> str:
    return re.sub(r"\s+", " ", (name or "").strip())


def _row_dicts_from_tuples(rows: list[tuple]) -> list[dict]:
    out = []
    for t in rows:
        out.append({
            "nco_code": t[0],
            "occupation_title": t[1],
            "code": t[0],
            "title": t[1],
            "division_code": t[2] or None,
            "division_title": t[3] or None,
            "subdivision_code": t[4] or None,
            "subdivision_title": t[5] or None,
            "group_code": t[6] or None,
            "group_title": t[7] or None,
            "family_code": t[8] or None,
            "family_title": t[9] or None,
            "qp_nos_reference": t[10] or None,
        })
    return out


def _load_hierarchy_nodes_file(path: str, standard_id_key: str) -> list[HierarchyNode]:
    with open(path, encoding="utf-8") as f:
        data = json.load(f)
    nodes = []
    for raw in data:
        nodes.append(
            HierarchyNode(
                standard_id=str(raw.get("standard") or raw.get("standard_id") or standard_id_key),
                code=str(raw["code"]),
                level=str(raw["level"]),
                title=str(raw.get("title") or ""),
                parent_code=(
                    str(raw["parent_code"])
                    if raw.get("parent_code") not in (None, "")
                    else None
                ),
                parent_level=(
                    str(raw["parent_level"])
                    if raw.get("parent_level") not in (None, "")
                    else None
                ),
            )
        )
    return nodes


def _replace_hierarchy_nodes(conn, standard_id: int, nodes: list[HierarchyNode]) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "DELETE FROM classification_standard_hierarchy_nodes WHERE standard_id = %s",
            (standard_id,),
        )
        if not nodes:
            return
        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO classification_standard_hierarchy_nodes (
                standard_id, level, code, title, parent_level, parent_code
            ) VALUES %s
            """,
            [
                (
                    standard_id,
                    n.level,
                    n.code,
                    n.title,
                    n.parent_level,
                    n.parent_code,
                )
                for n in nodes
            ],
            page_size=500,
        )


def _standard_select_columns() -> str:
    return """
        id, name, description, original_filename, row_count,
        is_selected, uploaded_by, created_at,
        config_key, validation_report, activation_blocked, content_hash
    """


def list_standards(conn) -> list[dict]:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        try:
            cur.execute(
                f"""
                SELECT {_standard_select_columns()}
                  FROM classification_standards
                 ORDER BY created_at DESC, id DESC
                """
            )
        except Exception:
            # Pre-migration fallback. Roll back the aborted statement first.
            try:
                conn.rollback()
            except Exception:
                pass
            cur.execute(
                """
                SELECT id, name, description, original_filename, row_count,
                       is_selected, uploaded_by, created_at
                  FROM classification_standards
                 ORDER BY created_at DESC, id DESC
                """
            )
        out = []
        for row in cur.fetchall():
            d = dict(row)
            if d.get("created_at") is not None:
                d["created_at"] = d["created_at"].isoformat()
            cfg = get_config(d.get("config_key")) or config_for_standard_name(d.get("name"))
            if cfg:
                d["config_key"] = d.get("config_key") or cfg.id
                d["header_code"] = cfg.header_code
                d["header_definition"] = cfg.header_definition
                d["display_levels"] = list(cfg.levels)
            out.append(d)
        return out


def _config_key_for_standard(meta: dict | None) -> str:
    if not meta:
        return ""
    key = meta.get("config_key") or config_for_standard_name(meta.get("name"))
    if hasattr(key, "id"):
        key = key.id
    return str(key or "")


def _reload_active_into_nco_table(conn, standard_id: int) -> int:
    """Replace nco_2015_codes with rows for the given standard."""
    from app.services.classification.nco_working_set import (
        clear_working_set_identity,
        matching_content_hash,
        read_loaded_matching_rows,
        write_working_set_identity,
    )

    try:
        with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
            cur.execute(
                "SELECT config_key, name FROM classification_standards WHERE id = %s",
                (standard_id,),
            )
            meta = cur.fetchone() or {}
            # Clear identity before the copy so a crash cannot leave a claimed hash.
            clear_working_set_identity(conn)
            cur.execute("DELETE FROM nco_2015_codes")
            cur.execute(
                """
                INSERT INTO nco_2015_codes (
                    nco_code, occupation_title,
                    division_code, division_title,
                    subdivision_code, subdivision_title,
                    group_code, group_title,
                    family_code, family_title,
                    qp_nos_reference
                )
                SELECT nco_code, occupation_title,
                       division_code, division_title,
                       subdivision_code, subdivision_title,
                       group_code, group_title,
                       family_code, family_title,
                       qp_nos_reference
                  FROM classification_standard_codes
                 WHERE standard_id = %s
                ON CONFLICT (nco_code) DO NOTHING
                """,
                (standard_id,),
            )
            # RealDictCursor → mapping; use an alias so we never index [0].
            cur.execute("SELECT COUNT(*) AS n FROM nco_2015_codes")
            count_row = cur.fetchone() or {}
            count = count_row.get("n", 0)
        loaded_rows = read_loaded_matching_rows(conn)
        content_hash = matching_content_hash(loaded_rows)
        write_working_set_identity(
            conn,
            standard_id=int(standard_id),
            content_hash=content_hash,
            config_key=_config_key_for_standard(dict(meta) if meta else None),
            row_count=int(count),
        )
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise
    _set_active_config_from_standard(dict(meta) if meta else None)
    _clear_matching_cache()
    return int(count)


def create_standard(
    conn,
    *,
    name: str,
    csv_bytes: bytes,
    original_filename: str | None = None,
    description: str | None = None,
    uploaded_by: str | None = None,
    select: bool = True,
    config_key: str | None = None,
    hierarchy_nodes: list[HierarchyNode] | None = None,
    validation_report: dict | None = None,
) -> dict:
    from app.services.classification.nco_match_lock import MATCH_LOCK

    with MATCH_LOCK:
        return _create_standard_locked(
            conn,
            name=name,
            csv_bytes=csv_bytes,
            original_filename=original_filename,
            description=description,
            uploaded_by=uploaded_by,
            select=select,
            config_key=config_key,
            hierarchy_nodes=hierarchy_nodes,
            validation_report=validation_report,
        )


def _create_standard_locked(
    conn,
    *,
    name: str,
    csv_bytes: bytes,
    original_filename: str | None = None,
    description: str | None = None,
    uploaded_by: str | None = None,
    select: bool = True,
    config_key: str | None = None,
    hierarchy_nodes: list[HierarchyNode] | None = None,
    validation_report: dict | None = None,
) -> dict:
    display_name = _slugify_name(name)
    if not display_name:
        raise ValueError("Name is required")
    rows = parse_concordance_csv(csv_bytes)
    row_dicts = _row_dicts_from_tuples(rows)
    cfg = get_config(config_key) or config_for_standard_name(display_name) or NCO_2015
    config_key = cfg.id

    if hierarchy_nodes is None:
        if cfg.id.startswith("nic_"):
            raise ValueError("NIC standards require hierarchy nodes at import time")
        hierarchy_nodes = derive_nco_nodes_from_leaves(row_dicts, standard_id=cfg.id)

    report_obj = None
    if validation_report is None:
        report_obj = validate_import(
            config=cfg, leaf_rows=row_dicts, nodes=hierarchy_nodes, standard_id=cfg.id
        )
        validation_report = report_obj.to_dict()
    activation_blocked = bool(
        (report_obj.activation_blocked if report_obj else validation_report.get("activation_blocked"))
    )
    if select and activation_blocked:
        select = False

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT id FROM classification_standards WHERE lower(name) = lower(%s)",
            (display_name,),
        )
        if cur.fetchone():
            raise ValueError(f'A classification standard named "{display_name}" already exists')

        if select:
            cur.execute("UPDATE classification_standards SET is_selected = FALSE")

        try:
            cur.execute(
                """
                INSERT INTO classification_standards (
                    name, description, original_filename, row_count,
                    is_selected, uploaded_by, config_key, validation_report,
                    activation_blocked
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, original_filename, row_count,
                          is_selected, uploaded_by, created_at, config_key,
                          validation_report, activation_blocked
                """,
                (
                    display_name,
                    (description or "").strip() or None,
                    (original_filename or "").strip() or None,
                    len(rows),
                    bool(select),
                    uploaded_by,
                    config_key,
                    psycopg2.extras.Json(validation_report),
                    activation_blocked,
                ),
            )
        except Exception:
            # Pre-migration: insert without new columns.
            cur.execute(
                """
                INSERT INTO classification_standards (
                    name, description, original_filename, row_count,
                    is_selected, uploaded_by
                ) VALUES (%s, %s, %s, %s, %s, %s)
                RETURNING id, name, description, original_filename, row_count,
                          is_selected, uploaded_by, created_at
                """,
                (
                    display_name,
                    (description or "").strip() or None,
                    (original_filename or "").strip() or None,
                    len(rows),
                    bool(select),
                    uploaded_by,
                ),
            )
        standard = dict(cur.fetchone())
        standard_id = standard["id"]

        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO classification_standard_codes (
                standard_id, nco_code, occupation_title,
                division_code, division_title,
                subdivision_code, subdivision_title,
                group_code, group_title,
                family_code, family_title,
                qp_nos_reference
            ) VALUES %s
            """,
            [(standard_id, *row) for row in rows],
            page_size=500,
        )

    try:
        _replace_hierarchy_nodes(conn, standard_id, hierarchy_nodes)
    except Exception:
        # Table may not exist until migration runs; NCO can derive at runtime.
        pass

    if select:
        _reload_active_into_nco_table(conn, standard_id)
    conn.commit()

    if standard.get("created_at") is not None:
        standard["created_at"] = standard["created_at"].isoformat()
    standard["validation_report"] = validation_report
    standard["activation_blocked"] = activation_blocked
    standard["config_key"] = config_key
    return standard


def select_standard(conn, standard_id: int) -> dict:
    from app.services.classification.nco_match_lock import MATCH_LOCK

    with MATCH_LOCK:
        return _select_standard_locked(conn, standard_id)


def _select_standard_locked(conn, standard_id: int) -> dict:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        try:
            cur.execute(
                f"""
                SELECT id, name, row_count, activation_blocked, config_key, validation_report
                  FROM classification_standards WHERE id = %s
                """,
                (standard_id,),
            )
        except Exception:
            cur.execute(
                "SELECT id, name, row_count FROM classification_standards WHERE id = %s",
                (standard_id,),
            )
        row = cur.fetchone()
        if not row:
            raise ValueError("Classification standard not found")
        if row.get("activation_blocked"):
            raise ValueError(
                "This classification standard failed structural validation and "
                "cannot be activated. Review its validation report."
            )
        cur.execute("UPDATE classification_standards SET is_selected = FALSE")
        cur.execute(
            "UPDATE classification_standards SET is_selected = TRUE WHERE id = %s",
            (standard_id,),
        )
    loaded = _reload_active_into_nco_table(conn, standard_id)
    conn.commit()
    return {
        "id": row["id"],
        "name": row["name"],
        "row_count": row["row_count"],
        "loaded": loaded,
        "config_key": row.get("config_key"),
        "validation_report": row.get("validation_report"),
    }


def delete_standard(conn, standard_id: int) -> dict:
    from app.services.classification.nco_match_lock import MATCH_LOCK

    with MATCH_LOCK:
        return _delete_standard_locked(conn, standard_id)


def _delete_standard_locked(conn, standard_id: int) -> dict:
    """Delete a standard and keep exactly one selected, loaded catalogue.

    * Deleted standard was **selected**: select the newest usable standard
      (clearing every other flag first) and load it.
    * Deleted standard was only **loaded** for Suggest: leave the user's
      selection alone and reload the standard that is already selected.
    """
    from app.services.classification.nco_working_set import (
        clear_working_set_identity,
        read_working_set_identity,
    )

    reload_id = None
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT id, name, is_selected FROM classification_standards WHERE id = %s",
            (standard_id,),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("Classification standard not found")
        was_selected = bool(row["is_selected"])
        cur.execute("DELETE FROM classification_standards WHERE id = %s", (standard_id,))

        identity = read_working_set_identity(conn)
        loaded_this = bool(identity and int(identity.get("standard_id") or 0) == int(standard_id))

        if was_selected:
            cur.execute(
                """
                SELECT id FROM classification_standards
                 WHERE COALESCE(activation_blocked, FALSE) = FALSE
                 ORDER BY created_at DESC, id DESC
                 LIMIT 1
                """
            )
            nxt = cur.fetchone()
            if nxt:
                reload_id = nxt["id"]
                # No DB constraint enforces a single selected row; keep it single here.
                cur.execute("UPDATE classification_standards SET is_selected = FALSE")
                cur.execute(
                    "UPDATE classification_standards SET is_selected = TRUE WHERE id = %s",
                    (reload_id,),
                )
        elif loaded_this:
            cur.execute(
                """
                SELECT id FROM classification_standards
                 WHERE is_selected = TRUE
                   AND COALESCE(activation_blocked, FALSE) = FALSE
                 ORDER BY id
                 LIMIT 1
                """
            )
            selected = cur.fetchone()
            if selected:
                reload_id = selected["id"]

        if (was_selected or loaded_this) and reload_id is None:
            # Nothing left to load: drop the deleted standard's working set.
            clear_working_set_identity(conn)
            cur.execute("DELETE FROM nco_2015_codes")

    if reload_id is not None:
        _reload_active_into_nco_table(conn, reload_id)
    elif was_selected or loaded_this:
        _clear_matching_cache()
    conn.commit()
    return {"deleted": standard_id, "name": row["name"]}


def ensure_selected_loaded(conn) -> int:
    """Reload the selected standard unless the DB working set already matches it."""
    from app.services.classification.nco_match_lock import MATCH_LOCK
    from app.services.classification.nco_working_set import working_set_matches

    with MATCH_LOCK:
        return _ensure_selected_loaded_locked(conn)


def _ensure_selected_loaded_locked(conn) -> int:
    from app.services.classification.nco_working_set import working_set_matches


    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, config_key, name, activation_blocked
              FROM classification_standards
             WHERE is_selected = TRUE
             LIMIT 1
            """
        )
        row = cur.fetchone()
        if not row:
            return 0
        if row.get("activation_blocked"):
            return 0
        config_key = _config_key_for_standard(dict(row))
        if working_set_matches(conn, standard_id=int(row["id"]), config_key=config_key):
            _set_active_config_from_standard(dict(row))
            return 0
    count = _reload_active_into_nco_table(conn, row["id"])
    conn.commit()
    return count


def load_standard_for_matching(conn, standard_id: int) -> int:
    """Load a specific standard into the matching working set for this request/job.

    Does not change Settings ``is_selected`` flags — Classify picks the standard
    per column. Rejects activation-blocked standards.
    """
    from app.services.classification.nco_match_lock import MATCH_LOCK

    with MATCH_LOCK:
        return _load_standard_for_matching_body(conn, standard_id)


def _load_standard_for_matching_body(conn, standard_id: int) -> int:
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        try:
            cur.execute(
                """
                SELECT id, name, config_key, activation_blocked
                  FROM classification_standards WHERE id = %s
                """,
                (standard_id,),
            )
        except Exception:
            cur.execute(
                "SELECT id, name FROM classification_standards WHERE id = %s",
                (standard_id,),
            )
        row = cur.fetchone()
        if not row:
            raise ValueError("Classification standard not found")
        if row.get("activation_blocked"):
            raise ValueError(
                "This classification standard failed structural validation and "
                "cannot be used for matching."
            )
    from app.services.classification.nco_working_set import working_set_matches

    return _load_standard_for_matching_locked(conn, standard_id, row, working_set_matches)


def _load_standard_for_matching_locked(conn, standard_id, row, working_set_matches) -> int:
    config_key = _config_key_for_standard(dict(row))
    if working_set_matches(conn, standard_id=int(standard_id), config_key=config_key):
        _set_active_config_from_standard(dict(row))
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM nco_2015_codes")
            count_row = cur.fetchone()
            count = count_row[0] if not isinstance(count_row, dict) else list(count_row.values())[0]
        return int(count or 0)
    try:
        count = _reload_active_into_nco_table(conn, int(standard_id))
        conn.commit()
        return count
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        raise


def resolve_concordance_csv_path(csv_path: str | None = None) -> str | None:
    candidates = []
    if csv_path:
        candidates.append(csv_path)
    candidates.extend(_DEFAULT_CSV_CANDIDATES)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _concordance_content_hash(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def replace_standard_content(
    conn,
    standard_id: int,
    *,
    csv_bytes: bytes,
    config_key: str | None = None,
    hierarchy_nodes: list[HierarchyNode] | None = None,
    validation_report: dict | None = None,
    original_filename: str | None = None,
) -> dict:
    """Transactionally replace codes + hierarchy nodes for an existing standard.

    Idempotent: DELETE codes / nodes then INSERT. If the standard is selected,
    reloads the matching working set. No duplicate or stale leaf rows remain.
    """
    from app.services.classification.nco_match_lock import MATCH_LOCK

    with MATCH_LOCK:
        return _replace_standard_content_locked(
            conn,
            standard_id,
            csv_bytes=csv_bytes,
            config_key=config_key,
            hierarchy_nodes=hierarchy_nodes,
            validation_report=validation_report,
            original_filename=original_filename,
        )


def _replace_standard_content_locked(
    conn,
    standard_id: int,
    *,
    csv_bytes: bytes,
    config_key: str | None = None,
    hierarchy_nodes: list[HierarchyNode] | None = None,
    validation_report: dict | None = None,
    original_filename: str | None = None,
) -> dict:
    rows = parse_concordance_csv(csv_bytes)
    row_dicts = _row_dicts_from_tuples(rows)
    content_hash = _concordance_content_hash(csv_bytes)

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            """
            SELECT id, name, is_selected, config_key
              FROM classification_standards WHERE id = %s
            """,
            (standard_id,),
        )
        existing = cur.fetchone()
        if not existing:
            raise ValueError("Classification standard not found")
        existing = dict(existing)

    cfg = (
        get_config(config_key)
        or get_config(existing.get("config_key"))
        or config_for_standard_name(existing.get("name"))
        or NCO_2015
    )
    config_key = cfg.id

    if hierarchy_nodes is None:
        if cfg.id.startswith("nic_"):
            raise ValueError("NIC standards require hierarchy nodes at import time")
        hierarchy_nodes = derive_nco_nodes_from_leaves(row_dicts, standard_id=cfg.id)

    report_obj = None
    if validation_report is None:
        report_obj = validate_import(
            config=cfg, leaf_rows=row_dicts, nodes=hierarchy_nodes, standard_id=cfg.id
        )
        validation_report = report_obj.to_dict()
    activation_blocked = bool(
        (report_obj.activation_blocked if report_obj else validation_report.get("activation_blocked"))
    )

    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "DELETE FROM classification_standard_codes WHERE standard_id = %s",
            (standard_id,),
        )
        psycopg2.extras.execute_values(
            cur,
            """
            INSERT INTO classification_standard_codes (
                standard_id, nco_code, occupation_title,
                division_code, division_title,
                subdivision_code, subdivision_title,
                group_code, group_title,
                family_code, family_title,
                qp_nos_reference
            ) VALUES %s
            """,
            [(standard_id, *row) for row in rows],
            page_size=500,
        )
        try:
            cur.execute(
                """
                UPDATE classification_standards
                   SET row_count = %s,
                       validation_report = %s,
                       activation_blocked = %s,
                       config_key = %s,
                       original_filename = COALESCE(%s, original_filename),
                       content_hash = %s
                 WHERE id = %s
                RETURNING id, name, description, original_filename, row_count,
                          is_selected, uploaded_by, created_at, config_key,
                          validation_report, activation_blocked
                """,
                (
                    len(rows),
                    psycopg2.extras.Json(validation_report),
                    activation_blocked,
                    config_key,
                    (original_filename or "").strip() or None,
                    content_hash,
                    standard_id,
                ),
            )
        except Exception:
            cur.execute(
                """
                UPDATE classification_standards
                   SET row_count = %s,
                       validation_report = %s,
                       activation_blocked = %s,
                       config_key = %s,
                       original_filename = COALESCE(%s, original_filename)
                 WHERE id = %s
                RETURNING id, name, description, original_filename, row_count,
                          is_selected, uploaded_by, created_at, config_key,
                          validation_report, activation_blocked
                """,
                (
                    len(rows),
                    psycopg2.extras.Json(validation_report),
                    activation_blocked,
                    config_key,
                    (original_filename or "").strip() or None,
                    standard_id,
                ),
            )
        standard = dict(cur.fetchone())

    try:
        _replace_hierarchy_nodes(conn, standard_id, hierarchy_nodes)
    except Exception:
        pass

    from app.services.classification.nco_working_set import (
        clear_working_set_identity,
        read_working_set_identity,
    )

    identity = read_working_set_identity(conn)
    loaded_this = bool(identity and int(identity.get("standard_id") or 0) == int(standard_id))
    if (standard.get("is_selected") or loaded_this) and not activation_blocked:
        _reload_active_into_nco_table(conn, standard_id)
    else:
        if loaded_this:
            clear_working_set_identity(conn)
        _clear_matching_cache()
    conn.commit()

    if standard.get("created_at") is not None:
        standard["created_at"] = standard["created_at"].isoformat()
    standard["validation_report"] = validation_report
    standard["activation_blocked"] = activation_blocked
    standard["config_key"] = config_key
    standard["content_hash"] = content_hash
    standard["replaced"] = True
    return standard


def _ensure_one_bundled(
    conn,
    cfg: StandardHierarchyConfig,
    *,
    has_selected: bool,
) -> dict | None:
    display_name = cfg.display_name
    existing_id = None
    existing_hash = None
    hash_column_available = True
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        try:
            cur.execute(
                """
                SELECT id, is_selected, content_hash
                  FROM classification_standards
                 WHERE lower(name) = lower(%s)
                """,
                (display_name,),
            )
        except Exception:
            hash_column_available = False
            cur.execute(
                """
                SELECT id, is_selected, row_count
                  FROM classification_standards
                 WHERE lower(name) = lower(%s)
                """,
                (display_name,),
            )
        row = cur.fetchone()
        if row:
            existing_id = int(row["id"])
            existing_hash = row.get("content_hash")

    concord = os.path.join(_DATA_DIR, cfg.concordance_filename or "")
    if not cfg.concordance_filename or not os.path.isfile(concord):
        if cfg.id == NCO_2015.id:
            path = resolve_concordance_csv_path()
            if not path:
                return None
            concord = path
        else:
            return None

    with open(concord, "rb") as f:
        raw = f.read()
    if not raw:
        return None

    nodes: list[HierarchyNode] | None = None
    report = None
    if cfg.hierarchy_nodes_filename:
        node_path = os.path.join(_DATA_DIR, cfg.hierarchy_nodes_filename)
        if os.path.isfile(node_path):
            nodes = _load_hierarchy_nodes_file(node_path, cfg.id)
            report_path = os.path.join(_DATA_DIR, f"{cfg.id}_validation_report.json")
            if os.path.isfile(report_path):
                with open(report_path, encoding="utf-8") as rf:
                    report = json.load(rf)

    new_hash = _concordance_content_hash(raw)

    # Existing standard: replace codes+nodes when bundled concordance changed.
    if existing_id is not None:
        if existing_hash and existing_hash == new_hash:
            return None
        # Without content_hash column we cannot cheaply detect drift — keep
        # legacy skip-if-exists behaviour to avoid re-importing on every request.
        if not hash_column_available:
            return None
        # Hash column present but NULL / mismatch → transactional replace.
        return replace_standard_content(
            conn,
            existing_id,
            csv_bytes=raw,
            config_key=cfg.id,
            hierarchy_nodes=nodes,
            validation_report=report,
            original_filename=os.path.basename(concord),
        )

    # Prefer selecting NCO when seeding fresh.
    want_select = (not has_selected) and (cfg.id == NCO_2015.id)
    created = create_standard(
        conn,
        name=display_name,
        csv_bytes=raw,
        original_filename=None,
        description="Pre-configured from backend",
        uploaded_by="system",
        select=want_select,
        config_key=cfg.id,
        hierarchy_nodes=nodes,
        validation_report=report,
    )
    # Persist content_hash when the column exists (best-effort).
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE classification_standards SET content_hash = %s WHERE id = %s",
                (new_hash, created["id"]),
            )
        conn.commit()
        created["content_hash"] = new_hash
    except Exception:
        pass
    return created


def ensure_bundled_nco_standard(
    conn,
    *,
    csv_path: str | None = None,
    name: str = BUNDLED_NCO_STANDARD_NAME,
) -> dict | None:
    """Auto-register bundled NCO 2015 (and NIC when data files are present).

    Kept name for call-site compatibility; also seeds NIC 2008 / 2025.
    """
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM classification_standards WHERE is_selected = TRUE"
        )
        has_selected = cur.fetchone()[0] > 0

    created_nco = None
    # Seed NCO first so it can take the default selection.
    for cfg in (NCO_2015, NIC_2008, NIC_2025):
        # Allow csv_path override only for NCO.
        if cfg.id == NCO_2015.id and csv_path:
            # Temporary: ensure path exists via resolve
            pass
        result = _ensure_one_bundled(conn, cfg, has_selected=has_selected)
        if result and cfg.id == NCO_2015.id:
            created_nco = result
        if result and result.get("is_selected"):
            has_selected = True
    # Legacy single-name path when only NCO requested by old callers.
    if name and name != BUNDLED_NCO_STANDARD_NAME and created_nco is None:
        return None
    return created_nco


def ensure_bundled_standards(conn) -> list[dict]:
    """Ensure all bundled configs are registered; return newly created rows."""
    created = []
    with conn.cursor() as cur:
        cur.execute(
            "SELECT COUNT(*) FROM classification_standards WHERE is_selected = TRUE"
        )
        has_selected = cur.fetchone()[0] > 0
    for cfg in all_bundled_configs():
        row = _ensure_one_bundled(conn, cfg, has_selected=has_selected)
        if row:
            created.append(row)
            if row.get("is_selected"):
                has_selected = True
    return created
