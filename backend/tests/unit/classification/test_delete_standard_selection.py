"""delete_standard keeps exactly one selected standard.

Uses an in-memory stand-in for ``classification_standards`` so the selection
rules run in the unit suite without Postgres.
"""
from __future__ import annotations

import pytest

from app.services.classification import nco_working_set
from app.services.standards import classification_standards as standards


class _FakeDb:
    def __init__(self, rows, loaded_id):
        # rows: list of dicts with id, name, is_selected, created_at, activation_blocked
        self.rows = [dict(r) for r in rows]
        self.loaded_id = loaded_id
        self.nco_rows_cleared = False
        self.committed = False

    def cursor(self, cursor_factory=None):
        return _FakeCursor(self)

    def commit(self):
        self.committed = True

    def rollback(self):
        pass


class _FakeCursor:
    def __init__(self, db):
        self.db = db
        self._result = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        q = " ".join(sql.split())
        rows = self.db.rows
        if q.startswith("SELECT id, name, is_selected FROM classification_standards WHERE id"):
            self._result = [r for r in rows if r["id"] == params[0]]
        elif q.startswith("DELETE FROM classification_standards WHERE id"):
            self.db.rows = [r for r in rows if r["id"] != params[0]]
        elif q.startswith("DELETE FROM nco_2015_codes"):
            self.db.nco_rows_cleared = True
        elif "WHERE is_selected = TRUE" in q and q.startswith("SELECT id"):
            self._result = sorted(
                (r for r in rows if r["is_selected"] and not r["activation_blocked"]),
                key=lambda r: r["id"],
            )[:1]
        elif q.startswith("SELECT id FROM classification_standards WHERE COALESCE(activation_blocked"):
            self._result = sorted(
                (r for r in rows if not r["activation_blocked"]),
                key=lambda r: (r["created_at"], r["id"]),
                reverse=True,
            )[:1]
        elif q == "UPDATE classification_standards SET is_selected = FALSE":
            for r in rows:
                r["is_selected"] = False
        elif q.startswith("UPDATE classification_standards SET is_selected = TRUE WHERE id"):
            for r in rows:
                if r["id"] == params[0]:
                    r["is_selected"] = True
        else:  # pragma: no cover - fail loudly if the SQL drifts
            raise AssertionError(f"unexpected SQL in fake: {q}")

    def fetchone(self):
        return dict(self._result[0]) if self._result else None


@pytest.fixture
def db_factory(monkeypatch):
    reloaded = []

    def make(rows, loaded_id):
        db = _FakeDb(rows, loaded_id)
        monkeypatch.setattr(
            nco_working_set,
            "read_working_set_identity",
            lambda conn: {"standard_id": conn.loaded_id} if conn.loaded_id else None,
        )
        monkeypatch.setattr(nco_working_set, "clear_working_set_identity", lambda conn: None)
        monkeypatch.setattr(
            standards, "_reload_active_into_nco_table", lambda conn, sid: reloaded.append(sid) or 0,
        )
        monkeypatch.setattr(standards, "_clear_matching_cache", lambda: None)
        return db

    make.reloaded = reloaded
    return make


def _rows():
    # NCO selected; NIC 2008 / NIC 2025 present, NIC 2025 newest.
    return [
        {"id": 1, "name": "NCO 2015", "is_selected": True, "created_at": 1, "activation_blocked": False},
        {"id": 2, "name": "NIC 2008", "is_selected": False, "created_at": 2, "activation_blocked": False},
        {"id": 3, "name": "NIC 2025", "is_selected": False, "created_at": 3, "activation_blocked": False},
    ]


def _selected(db):
    return [r["id"] for r in db.rows if r["is_selected"]]


def test_delete_loaded_but_unselected_keeps_user_selection(db_factory):
    db = db_factory(_rows(), loaded_id=2)  # Suggest last loaded NIC 2008
    standards._delete_standard_locked(db, 2)
    assert _selected(db) == [1]
    assert db_factory.reloaded == [1]
    assert db.committed


def test_delete_selected_picks_one_newest_standard(db_factory):
    rows = _rows()
    rows[2]["is_selected"] = True  # stray second flag from an older bug
    db = db_factory(rows, loaded_id=1)
    standards._delete_standard_locked(db, 1)
    assert _selected(db) == [3]
    assert db_factory.reloaded == [3]


def test_delete_unrelated_standard_changes_nothing(db_factory):
    db = db_factory(_rows(), loaded_id=1)
    standards._delete_standard_locked(db, 3)
    assert _selected(db) == [1]
    assert db_factory.reloaded == []
    assert not db.nco_rows_cleared


def test_delete_last_standard_clears_working_set(db_factory):
    db = db_factory([_rows()[0]], loaded_id=1)
    standards._delete_standard_locked(db, 1)
    assert db.rows == []
    assert db_factory.reloaded == []
    assert db.nco_rows_cleared
