"""Acceptance matrix: a saved table edit reaches Classify for every format.

{pdf, xls, xlsx, csv} x {E1..E4} x {cell_value, join_rows, rename_column,
add_delete_column, title} = 80 cases, driven through the real HTTP routes
(upload -> /result -> PATCH -> Continue -> Grouping -> push -> Classify)
against a real PostgreSQL database.

Entry points:
  E1  edit in Preview before Continue
  E2  Continue, back from Grouping, edit in Preview, Continue again
  E3  as E2, but the edit is saved from the table-editor tab and Preview
      refetches before Continue
  E4  as E2, after a first push (and steward codes); the edit is re-pushed

Fixtures live in tests/fixtures/edit_matrix/ (see make_fixtures.py). Embeddings
are the local deterministic hash; LLM provider keys are cleared so no remote
call is made.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
from sqlalchemy import text

pytestmark = [pytest.mark.postgres, pytest.mark.slow]

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "edit_matrix"
FORMATS = {
    "pdf": ("edit_matrix.pdf", "pdf"),
    "xls": ("edit_matrix.xls", "excel"),
    "xlsx": ("edit_matrix.xlsx", "excel"),
    "csv": ("edit_matrix.csv", "csv"),
}
ENTRIES = ("E1", "E2", "E3", "E4")
EDITS = ("cell_value", "join_rows", "rename_column", "add_delete_column", "title")
CASES = [
    pytest.param(fmt, entry, edit, id=f"{fmt}-{entry}-{edit}")
    for fmt in FORMATS
    for entry in ENTRIES
    for edit in EDITS
]
PROTOCOL = {"X-Dhara-Review-Protocol": "2"}
LABEL_COLUMN = "Industry"
LLM_ENV_KEYS = (
    "OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY",
    "LLM_API_KEY", "OPENROUTER_API_KEY", "GROQ_API_KEY",
)


def test_matrix_has_exactly_80_cases():
    ids = {p.id for p in CASES}
    assert len(CASES) == 80 and len(ids) == 80


# ── helpers ──────────────────────────────────────────────────────────────


def _col_name(col) -> str:
    return str(col.get("name") if isinstance(col, dict) else col)


def _cell(v) -> str:
    return "" if v is None else str(v).strip()


def _norm_rows(rows) -> list[list[str]]:
    return [[_cell(v) for v in row] for row in rows or []]


def _row_dicts(columns, rows) -> list[dict]:
    names = [_col_name(c) for c in columns]
    return [{names[j]: _cell(row[j] if j < len(row) else None) for j in range(len(names))} for row in rows]


def _public_row_data(rd: dict) -> dict:
    """Strip positional ``__iN`` keys so push comparisons match leaf name dicts.

    Publish always stores ``__i0…`` alongside unique leaf names; equality checks
    in this matrix care about steward-visible values, not storage keys.
    """
    from app.services.catalogue.row_storage import is_pos_key

    if not isinstance(rd, dict):
        return {}
    return {k: _cell(v) for k, v in rd.items() if not is_pos_key(k)}


def _apply_edit(table: dict, edit: str) -> dict:
    """Return the PATCH payload (full edited fields) for ``edit``."""
    columns = [dict(c) if isinstance(c, dict) else {"name": c} for c in table["columns"]]
    rows = [list(r) for r in table["rows"]]
    if edit == "cell_value":
        rows[0][0] = "Basic metals"
        return {"rows": rows}
    if edit == "join_rows":
        labels = [_cell(r[0]) for r in rows]
        i = next((k for k, lab in enumerate(labels) if lab.endswith("&")), len(rows) - 2)
        top, bottom = rows[i], rows[i + 1]
        joined = [
            f"{_cell(top[0])} {_cell(bottom[0])}".strip(),
            *[top[j] if _cell(top[j]) else bottom[j] for j in range(1, len(top))],
        ]
        rows[i : i + 2] = [joined]
        return {"rows": rows}
    if edit == "rename_column":
        columns[0]["name"] = "Industry group"
        return {"columns": columns}
    if edit == "add_delete_column":
        drop = next(j for j, c in enumerate(columns) if _col_name(c) == "Workers")
        occupations = ["Fitter", "Welder", "Machinist", "Weaver", "Packer", "Driver"]
        columns = [c for j, c in enumerate(columns) if j != drop] + [{"name": "Occupation"}]
        rows = [
            [v for j, v in enumerate(r) if j != drop] + [occupations[k % len(occupations)]]
            for k, r in enumerate(rows)
        ]
        return {"columns": columns, "rows": rows}
    if edit == "title":
        return {"title": "Factories by industry (revised)"}
    raise AssertionError(edit)


def _expected(table: dict, payload: dict) -> dict:
    return {
        "title": payload.get("title", table.get("title")),
        "columns": [_col_name(c) for c in payload.get("columns", table["columns"])],
        "rows": _norm_rows(payload.get("rows", table["rows"])),
    }


def _cls_key(name: str) -> str:
    """Classification keys store spaces as underscores ("Industry group" -> "Industry_group")."""
    return "_".join(str(name).replace("_", " ").split()).casefold()


def _label_column(expected: dict) -> str:
    return expected["columns"][0]


def _continue_entry(t: dict) -> dict:
    entry = {
        "table_id": t["table_id"],
        "review_rev": t.get("review_rev") or 0,
        "title": t.get("title"),
        "rows": t.get("rows"),
        "columns": t.get("columns"),
    }
    for key in ("cell_merges", "cell_merges_explicit"):
        if key in t:
            entry[key] = t[key]
    return entry


class Flow:
    """One upload + its review/push lifecycle through the real routes."""

    def __init__(self, client, headers, engine, fmt):
        self.c, self.h, self.engine, self.fmt = client, headers, engine, fmt
        self.seq = 0
        name, kind = FORMATS[fmt]
        data = (FIXTURES / name).read_bytes()
        r = self.c.post("/api/upload", files={"file": (name, data)}, data={"type": kind}, headers=self.h)
        assert r.status_code == 200, r.text
        self.job_id = r.json()["job_id"]
        deadline = time.time() + 120
        while True:
            st = self.c.get(f"/api/pdf/jobs/{self.job_id}", headers=self.h).json()
            if st.get("status") == "done":
                break
            assert st.get("status") not in ("error", "failed"), st
            assert time.time() < deadline, "extraction timed out"
            time.sleep(0.2)
        tables = self.result()
        self.edited_id = next(
            t["table_id"] for t in tables if _col_name(t["columns"][0]) == LABEL_COLUMN
        )
        others = [t for t in tables if t["table_id"] != self.edited_id]
        self.other_id = others[0]["table_id"] if others else None

    def result(self) -> list[dict]:
        r = self.c.get(f"/api/pdf/jobs/{self.job_id}/result", headers=self.h)
        assert r.status_code == 200, r.text
        return r.json()["tables"]

    def table(self, table_id, tables=None) -> dict:
        return next(t for t in (tables or self.result()) if t["table_id"] == table_id)

    def patch(self, table: dict, payload: dict, client_id: str) -> dict:
        self.seq += 1
        body = {
            **payload,
            "base_rev": table.get("review_rev") or 0,
            "edit_seq": self.seq,
            "client_instance_id": client_id,
        }
        r = self.c.patch(
            f"/api/pdf/jobs/{self.job_id}/tables/{table['table_id']}",
            json=body,
            headers={**self.h, **PROTOCOL},
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert out.get("cache_synced", True) is not False, out
        return out

    def continue_(self, tables: list[dict]) -> dict:
        r = self.c.post(
            f"/api/pdf/jobs/{self.job_id}/persist-approved",
            json={"tables": [_continue_entry(t) for t in tables]},
            headers={**self.h, **PROTOCOL},
        )
        assert r.status_code == 200, r.text
        out = r.json()
        assert not out.get("stale_tables"), out
        return out

    def back_from_grouping(self) -> list[dict]:
        r = self.c.get(f"/api/pdf/jobs/{self.job_id}/grouping", headers=self.h)
        assert r.status_code == 200, r.text
        return self.result()

    def push(self) -> str:
        with self.engine.connect() as conn:
            pks = [
                str(pk)
                for (pk,) in conn.execute(
                    text(
                        "SELECT id FROM pdf_tables WHERE job_id = :j AND deleted_at IS NULL "
                        "ORDER BY table_id"
                    ),
                    {"j": self.job_id},
                )
            ]
        groups = [{
            "metadata": {"title": "Edit matrix", "product": "Edit matrix"},
            "matched_tables": [{"table": {"_uid": pk}} for pk in pks],
        }]
        r = self.c.post(
            "/api/catalogue/batch-push",
            data={"groups_json": json.dumps(groups), "pdf_job_id": self.job_id},
            headers=self.h,
        )
        assert r.status_code == 200, r.text
        metadata_id = r.json()["results"][0]["metadata_id"]
        linked = self.c.get(f"/api/pdf/jobs/{self.job_id}/metadata-groups", headers=self.h)
        assert linked.status_code == 200, linked.text
        assert linked.json() == {
            "job_id": self.job_id, "metadata_ids": [metadata_id], "source": "recorded",
        }
        return metadata_id

    def classify(self, metadata_id: str) -> dict[str, dict]:
        r = self.c.get(f"/api/catalogue/metadata-groups/{metadata_id}/classifications", headers=self.h)
        assert r.status_code == 200, r.text
        return {c["name"]: c for c in r.json()["columns"]}

    def stored_classifications(self, metadata_id: str) -> dict:
        with self.engine.connect() as conn:
            raw = conn.execute(
                text("SELECT classifications FROM metadata_groups WHERE metadata_id = :m"),
                {"m": metadata_id},
            ).scalar()
        if isinstance(raw, str):
            raw = json.loads(raw)
        return raw if isinstance(raw, dict) else {}

    def set_codes(self, metadata_id: str, column: str, codes: list[dict]) -> None:
        r = self.c.patch(
            f"/api/catalogue/metadata-groups/{metadata_id}/classifications",
            json={"column_name": column, "codes": codes},
            headers=self.h,
        )
        assert r.status_code == 200, r.text

    def sql_row(self, table_id: str) -> dict:
        with self.engine.connect() as conn:
            row = conn.execute(
                text(
                    "SELECT title, columns, source_rows AS rows, cache_rev FROM pdf_tables "
                    "WHERE job_id = :j AND table_id = :t AND deleted_at IS NULL"
                ),
                {"j": self.job_id, "t": table_id},
            ).mappings().first()
            reviews = conn.execute(
                text("SELECT reviews FROM pdf_jobs WHERE job_id = :j"), {"j": self.job_id}
            ).scalar()
        assert row is not None
        review = (reviews or {}).get(table_id) or {}
        return {**dict(row), "review_rev": review.get("review_rev")}

    def pushed_rows(self, metadata_id: str) -> dict[str, dict]:
        """dataset title -> {"columns": set, "rows": [dict]} for the group."""
        out: dict[str, dict] = {}
        with self.engine.connect() as conn:
            for ds_id, title in conn.execute(
                text("SELECT dataset_id, title FROM datasets WHERE metadata_id = :m"),
                {"m": metadata_id},
            ):
                rows = [
                    _public_row_data(rd or {})
                    for (rd,) in conn.execute(
                        text(
                            "SELECT row_data FROM dataset_rows WHERE dataset_id = :d "
                            "ORDER BY row_index"
                        ),
                        {"d": ds_id},
                    )
                ]
                out[ds_id] = {"title": title, "rows": rows}
        return out


# ── fixtures ─────────────────────────────────────────────────────────────


@pytest.fixture(scope="module")
def api(pg_url, tmp_path_factory):
    import uuid

    from fastapi.testclient import TestClient
    from sqlalchemy import create_engine

    from app.core import security as _auth
    from app.core.config import clear_settings_cache
    from app.db.repositories import organisations as org_repo
    from app.db.repositories import users as user_repo
    from app.db.session import session_scope
    from app.main import app
    from app.services.classification import column_match_probe

    data_dir = tmp_path_factory.mktemp("matrix_data")
    mp = pytest.MonkeyPatch()
    mp.setenv("DHARA_INLINE_JOBS", "1")
    mp.setenv("UPLOAD_ARCHIVE_PATH", str(data_dir))
    mp.setenv("DHARA_DATA_DIR", str(data_dir))
    mp.setenv("STORAGE_LOCAL_PATH", str(data_dir / "object_store"))
    mp.setattr(column_match_probe, "_CACHE_DIR", data_dir / "classify_probe_cache")
    for key in LLM_ENV_KEYS:
        mp.delenv(key, raising=False)
    clear_settings_cache()
    email = f"matrix-{uuid.uuid4().hex[:8]}@example.gov.in"
    with session_scope() as s:
        user = user_repo.create_user(s, email, _auth.hash_password("matrix-pass-123"), "Matrix", "DES")
        org_repo.ensure_membership(s, user, role="data_steward")
        uid = user.id
    headers = {"Authorization": f"Bearer {_auth.create_token(uid, email=email)}"}
    engine = create_engine(pg_url, pool_pre_ping=True)
    with TestClient(app) as client:
        yield client, headers, engine
    engine.dispose()
    mp.undo()
    clear_settings_cache()


# ── the matrix ───────────────────────────────────────────────────────────


@pytest.mark.parametrize("fmt,entry,edit", CASES)
def test_edit_reaches_classify(api, fmt, entry, edit):
    from app.services.classification.classifications import _is_classify_display_column

    client, headers, engine = api
    flow = Flow(client, headers, engine, fmt)
    original = flow.result()
    orig_edited = flow.table(flow.edited_id, original)
    orig_other = flow.table(flow.other_id, original) if flow.other_id else None

    first_metadata = None
    if entry == "E1":
        payload = _apply_edit(orig_edited, edit)
        flow.patch(orig_edited, payload, client_id="preview")
        flow.continue_(flow.result())
    else:
        flow.continue_(original)
        if entry == "E4":
            first_metadata = flow.push()
            first_cls = flow.classify(first_metadata)
            first_stored = flow.stored_classifications(first_metadata)
            stored_label = next(
                (k for k in first_stored if _cls_key(k) == _cls_key(LABEL_COLUMN)),
                None,
            )
            source_codes = (
                first_cls[LABEL_COLUMN]["codes"]
                if LABEL_COLUMN in first_cls
                else first_stored.get(stored_label) or []
            )
            labels = [c["value"] for c in source_codes]
            flow.set_codes(
                first_metadata,
                LABEL_COLUMN,
                [{"code": f"C{i + 1}", "value": v, "definition": None} for i, v in enumerate(labels)],
            )
        preview = flow.back_from_grouping()
        current = flow.table(flow.edited_id, preview)
        payload = _apply_edit(current, edit)
        if entry == "E3":
            editor_view = flow.table(flow.edited_id)
            flow.patch(editor_view, payload, client_id="editor-tab")
            preview = flow.result()
        else:
            flow.patch(current, payload, client_id="preview")
            preview = flow.result()
        flow.continue_(preview)

    expected = _expected(orig_edited, payload)

    # Preview (/result) and the editor reload show the edit.
    for view in (flow.result(), flow.result()):
        t = flow.table(flow.edited_id, view)
        assert [_col_name(c) for c in t["columns"]] == expected["columns"]
        assert _norm_rows(t["rows"]) == expected["rows"]
        assert (t.get("title") or None) == (expected["title"] or None)

    # The pdf_tables cache row holds the edit at the current revision.
    row = flow.sql_row(flow.edited_id)
    assert row["cache_rev"] == row["review_rev"]
    assert [_col_name(c) for c in row["columns"]] == expected["columns"]
    assert _norm_rows(row["rows"]) == expected["rows"]

    # Push: dataset_rows carry the edit.
    metadata_id = flow.push()
    pushed = flow.pushed_rows(metadata_id)
    want_rows = _row_dicts(expected["columns"], expected["rows"])
    edited_ds = [d for d in pushed.values() if d["rows"] == want_rows]
    assert len(edited_ds) == 1, pushed
    if expected["title"]:
        assert edited_ds[0]["title"] == expected["title"]

    # Classify GET is values-only. The matrix Industry labels do not hit
    # NCO/NIC/LGD, so the chip stays hidden; stored labels still carry the edit.
    cls = flow.classify(metadata_id)
    stored = flow.stored_classifications(metadata_id)
    want_labels = {r[0] for r in expected["rows"] if r[0]}
    stored_label = next(
        (k for k in stored if _cls_key(k) == _cls_key(_label_column(expected))), None
    )
    assert stored_label is not None, sorted(stored)
    stored_codes = stored[stored_label]
    assert {c["value"] for c in stored_codes} == want_labels
    label = next(
        (k for k in cls if _cls_key(k) == _cls_key(_label_column(expected))), None
    )
    if label is None:
        from app.services.classification.classifications import _enrich_column_with_probe
        payload = _enrich_column_with_probe({
            "name": _label_column(expected),
            "codes": stored_codes,
        })
        assert not _is_classify_display_column(payload)
    else:
        payload = cls[label]
        assert {c["value"] for c in payload["codes"]} == want_labels
        assert _is_classify_display_column(payload)
    if edit == "add_delete_column":
        assert "Occupation" in cls
        assert {c["value"] for c in cls["Occupation"]["codes"]} == {r[-1] for r in expected["rows"]}
        assert _is_classify_display_column(cls["Occupation"])

    if entry == "E4" and edit != "rename_column":
        # Values that survived the edit keep the steward's codes; new ones start empty.
        before_codes = {v: f"C{i + 1}" for i, v in enumerate(labels)}
        after_codes = stored_codes
        for c in after_codes:
            assert c.get("code", "") == before_codes.get(c["value"], ""), c

    # Isolation: the other table and the untouched column are unchanged.
    if orig_other is not None:
        other_now = flow.table(flow.other_id)
        assert _norm_rows(other_now["rows"]) == _norm_rows(orig_other["rows"])
        assert [_col_name(c) for c in other_now["columns"]] == [
            _col_name(c) for c in orig_other["columns"]
        ]
        other_rows = _row_dicts(orig_other["columns"], orig_other["rows"])
        assert any(d["rows"] == other_rows for d in pushed.values())
    if edit in ("cell_value", "rename_column", "title"):
        units = [r[1] for r in expected["rows"]]
        assert units == [_cell(r[1]) for r in orig_edited["rows"]]
