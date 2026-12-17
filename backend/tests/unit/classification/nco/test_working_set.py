"""Stage 2: deterministic working-set hash and skip-reload identity."""

from __future__ import annotations

from unittest.mock import MagicMock


from app.services.classification.nco_working_set import (
    MATCHING_FIELDS,
    matching_content_hash,
    normalized_db_identity,
)


def _row(**overrides):
    base = {
        "nco_code": "2512.0100",
        "occupation_title": "Software Developer",
        "division_code": "25",
        "division_title": "ICT",
        "subdivision_code": "251",
        "subdivision_title": "Software",
        "group_code": "2512",
        "group_title": "Developers",
        "family_code": "2512.01",
        "family_title": "Developers nec",
    }
    base.update(overrides)
    return base


def test_hash_is_order_and_null_stable():
    a = _row(family_title=None)
    b = _row(family_title="")
    h1 = matching_content_hash([a, _row(nco_code="2512.0200")])
    h2 = matching_content_hash([_row(nco_code="2512.0200"), b])
    assert h1 == h2


def test_hash_changes_when_matching_field_changes():
    original = matching_content_hash([_row()])
    for field in MATCHING_FIELDS:
        changed = _row(**{field: "CHANGED"})
        assert matching_content_hash([changed]) != original, field


def test_hash_ignores_qp_nos_reference_and_is_not_row_count():
    with_qp = _row()
    with_qp["qp_nos_reference"] = "QP-1"
    assert matching_content_hash([_row()]) == matching_content_hash([with_qp])
    same_count_edit = matching_content_hash([_row(occupation_title="Edited title")])
    assert same_count_edit != matching_content_hash([_row()])
    # Identity hash is SHA-256 of matching fields, not a row count or CSV digest.
    assert matching_content_hash([_row()]) != str(1)
    assert len(matching_content_hash([_row()])) == 64


def test_hash_source_is_loaded_rows_not_csv_bytes():
    csv_bytes = b"NCO_2015_Code,Occupation_Title\n2512.0100,Software Developer\n"
    import hashlib

    assert matching_content_hash([_row()]) != hashlib.sha256(csv_bytes).hexdigest()


def test_normalized_db_identity_strips_credentials(monkeypatch):
    monkeypatch.setenv(
        "DATABASE_URL",
        "postgresql://dhara:secret@Postgres:5432/dhara",
    )
    from app.core import config as cfg

    cfg.get_settings.cache_clear()
    host, name = normalized_db_identity()
    assert host == "postgres"
    assert name == "dhara"
    assert "secret" not in host
    assert "secret" not in name
    cfg.get_settings.cache_clear()


def test_skip_reload_does_not_rebuild_when_identity_matches(monkeypatch):
    from app.services.standards import classification_standards as standards

    conn = MagicMock()
    monkeypatch.setattr(
        standards,
        "_reload_active_into_nco_table",
        lambda *a, **k: (_ for _ in ()).throw(AssertionError("reloaded")),
    )
    monkeypatch.setattr(
        "app.services.classification.nco_working_set.working_set_matches",
        lambda conn, standard_id, config_key: True,
    )

    class _Cur:
        def __init__(self):
            self._sql = ""

        def execute(self, sql, params=None):
            self._sql = " ".join(str(sql).split()).lower()

        def fetchone(self):
            if "from classification_standards" in self._sql:
                return {
                    "id": 4,
                    "name": "NIC 2008",
                    "config_key": "nic_2008",
                    "activation_blocked": False,
                }
            return (12,)

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    conn.cursor.return_value = _Cur()
    monkeypatch.setattr(standards, "_set_active_config_from_standard", lambda meta: None)
    count = standards.load_standard_for_matching(conn, 4)
    assert count == 12


def test_stale_identity_forces_reload(monkeypatch):
    from app.services.standards import classification_standards as standards

    reloads = []

    def _reload(conn, standard_id):
        reloads.append(standard_id)
        return 9

    monkeypatch.setattr(standards, "_reload_active_into_nco_table", _reload)
    monkeypatch.setattr(
        "app.services.classification.nco_working_set.working_set_matches",
        lambda conn, standard_id, config_key: False,
    )

    class _Cur:
        def execute(self, sql, params=None):
            self._sql = " ".join(str(sql).split()).lower()

        def fetchone(self):
            return {
                "id": 7,
                "name": "NIC 2025",
                "config_key": "nic_2025",
                "activation_blocked": False,
            }

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    conn = MagicMock()
    conn.cursor.return_value = _Cur()
    count = standards.load_standard_for_matching(conn, 7)
    assert count == 9
    assert reloads == [7]
