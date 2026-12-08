"""Classification standards stored in Postgres (uploads + bundled NCO/NIC).

Matching reads the active working set from ``nco_2015_codes``. Selecting a
standard replaces that table and loads parent-linked hierarchy nodes for the
generic hierarchy engine. Validation reports are persisted on the standard.
"""
from __future__ import annotations

import csv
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
_LEAF_CODE_COLUMNS = (
    "NCO_2015_Code",
    "NIC_2008_Code",
    "NIC_2025_Code",
    "Code",
)
_LEAF_TITLE_COLUMNS = (
    "Occupation_Title",
    "Industry_Title",
    "Title",
)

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


def parse_concordance_csv(content: bytes | str) -> list[tuple]:
    """Parse a classification CSV into insert tuples for nco_2015_codes shape.

    Accepts NCO / NIC leaf column aliases. Codes are kept as strings.
    """
    if isinstance(content, bytes):
        text = content.decode("utf-8-sig")
    else:
        text = content.lstrip("\ufeff")
    reader = csv.DictReader(io.StringIO(text))
    if not reader.fieldnames:
        raise ValueError("CSV has no header row")
    fields = {(f or "").strip() for f in reader.fieldnames}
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
        code = str(r.get(code_col) or "").strip()
        title = str(r.get(title_col) or "").strip()
        if not code or not title:
            continue
        rows.append((
            code,
            title,
            str(r.get("Division_Code") or "").strip(),
            str(r.get("Division_Title") or "").strip(),
            str(r.get("SubDivision_Code") or "").strip(),
            str(r.get("SubDivision_Title") or "").strip(),
            str(r.get("Group_Code") or "").strip(),
            str(r.get("Group_Title") or "").strip(),
            str(r.get("Family_Code") or "").strip(),
            str(r.get("Family_Title") or "").strip(),
            str(r.get("QP_NOS_Reference") or "").strip(),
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
        config_key, validation_report, activation_blocked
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
            # Pre-migration fallback.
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


def _reload_active_into_nco_table(conn, standard_id: int) -> int:
    """Replace nco_2015_codes with rows for the given standard."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute(
            "SELECT config_key, name FROM classification_standards WHERE id = %s",
            (standard_id,),
        )
        meta = cur.fetchone() or {}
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
    next_id = None
    was_selected = False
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
        if was_selected:
            cur.execute("DELETE FROM nco_2015_codes")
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
                next_id = nxt["id"]
                cur.execute(
                    "UPDATE classification_standards SET is_selected = TRUE WHERE id = %s",
                    (next_id,),
                )
    if next_id is not None:
        _reload_active_into_nco_table(conn, next_id)
    elif was_selected:
        _clear_matching_cache()
    conn.commit()
    return {"deleted": standard_id, "name": row["name"]}


def ensure_selected_loaded(conn) -> int:
    """If a standard is selected but nco_2015_codes is empty, reload it."""
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
        cur.execute("SELECT COUNT(*) AS n FROM nco_2015_codes")
        n = cur.fetchone()["n"]
        if n > 0:
            cur.execute(
                """
                SELECT config_key, name FROM classification_standards
                 WHERE is_selected = TRUE LIMIT 1
                """
            )
            meta = cur.fetchone()
            _set_active_config_from_standard(dict(meta) if meta else None)
            return 0
        cur.execute(
            """
            SELECT id FROM classification_standards
             WHERE is_selected = TRUE
               AND COALESCE(activation_blocked, FALSE) = FALSE
             LIMIT 1
            """
        )
        row = cur.fetchone()
        if not row:
            return 0
    count = _reload_active_into_nco_table(conn, row["id"])
    conn.commit()
    return count


def load_standard_for_matching(conn, standard_id: int) -> int:
    """Load a specific standard into the matching working set for this request/job.

    Does not change Settings ``is_selected`` flags — Classify picks the standard
    per column. Rejects activation-blocked standards.
    """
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
    count = _reload_active_into_nco_table(conn, int(standard_id))
    conn.commit()
    return count


def resolve_concordance_csv_path(csv_path: str | None = None) -> str | None:
    candidates = []
    if csv_path:
        candidates.append(csv_path)
    candidates.extend(_DEFAULT_CSV_CANDIDATES)
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    return None


def _ensure_one_bundled(
    conn,
    cfg: StandardHierarchyConfig,
    *,
    has_selected: bool,
) -> dict | None:
    display_name = cfg.display_name
    with conn.cursor() as cur:
        cur.execute(
            "SELECT id FROM classification_standards WHERE lower(name) = lower(%s)",
            (display_name,),
        )
        if cur.fetchone():
            return None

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

    # Prefer selecting NCO when seeding fresh.
    want_select = (not has_selected) and (cfg.id == NCO_2015.id)
    return create_standard(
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
