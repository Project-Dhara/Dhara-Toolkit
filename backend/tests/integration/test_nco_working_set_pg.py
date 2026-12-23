"""NCO/NIC working set against a live database: reload, skip-reload and identity.

The pure hashing and identity tests are in tests/unit/classification/nco/test_working_set.py.
"""

from __future__ import annotations

import pytest

pytestmark = pytest.mark.postgres


def _live_conn():
    from app.db.psycopg import get_connection

    try:
        conn = get_connection()
    except Exception as exc:
        pytest.skip(f"postgres unavailable: {exc}")
    return conn


def _first_usable_standards(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, config_key, name
              FROM classification_standards
             WHERE COALESCE(activation_blocked, FALSE) = FALSE
             ORDER BY id
            """
        )
        rows = cur.fetchall()
    out = []
    for row in rows:
        if isinstance(row, dict):
            out.append(row)
        else:
            out.append({"id": row[0], "config_key": row[1], "name": row[2]})
    return out


def test_second_load_skips_rebuild_and_keeps_warm_embedder():
    from app.services.classification import nco_embedder
    from app.services.classification.nco_working_set import (
        matching_content_hash,
        read_loaded_matching_rows,
        read_working_set_identity,
    )
    from app.services.standards.classification_standards import load_standard_for_matching

    conn = _live_conn()
    try:
        standards = _first_usable_standards(conn)
        if not standards:
            pytest.skip("no classification standards")
        standard_id = int(standards[0]["id"])
        nco_embedder._EMBEDDER = object()
        warm = nco_embedder._EMBEDDER
        first = load_standard_for_matching(conn, standard_id)
        identity = read_working_set_identity(conn)
        assert identity is not None
        assert identity["content_hash"] == matching_content_hash(read_loaded_matching_rows(conn))
        with conn.cursor() as cur:
            cur.execute("SELECT xmin::text, nco_code FROM nco_2015_codes ORDER BY nco_code LIMIT 1")
            before = cur.fetchone()
        second = load_standard_for_matching(conn, standard_id)
        assert second == first
        assert nco_embedder._EMBEDDER is warm
        with conn.cursor() as cur:
            cur.execute("SELECT xmin::text, nco_code FROM nco_2015_codes ORDER BY nco_code LIMIT 1")
            after = cur.fetchone()
        assert after == before
    finally:
        conn.close()
        nco_embedder.clear_embedder()


def test_in_place_leaf_edit_forces_reload_without_row_count_change():
    from app.services.classification.nco_working_set import (
        matching_content_hash,
        read_loaded_matching_rows,
        read_working_set_identity,
    )
    from app.services.standards.classification_standards import load_standard_for_matching

    conn = _live_conn()
    try:
        standards = _first_usable_standards(conn)
        if not standards:
            pytest.skip("no classification standards")
        standard_id = int(standards[0]["id"])
        load_standard_for_matching(conn, standard_id)
        identity_before = read_working_set_identity(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM nco_2015_codes")
            count_before = cur.fetchone()[0]
            cur.execute(
                """
                UPDATE nco_2015_codes
                   SET occupation_title = occupation_title || ' x'
                 WHERE nco_code = (SELECT nco_code FROM nco_2015_codes ORDER BY nco_code LIMIT 1)
                """
            )
        conn.commit()
        live_hash = matching_content_hash(read_loaded_matching_rows(conn))
        assert live_hash != identity_before["content_hash"]
        load_standard_for_matching(conn, standard_id)
        identity_after = read_working_set_identity(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT COUNT(*) FROM nco_2015_codes")
            count_after = cur.fetchone()[0]
        assert count_after == count_before
        assert identity_after["content_hash"] == matching_content_hash(
            read_loaded_matching_rows(conn)
        )
        assert identity_after["content_hash"] == identity_before["content_hash"]
        restored_title_hash = matching_content_hash(read_loaded_matching_rows(conn))
        assert restored_title_hash == identity_before["content_hash"]
    finally:
        conn.close()


def test_stale_host_or_row_count_forces_reload():
    from app.services.classification.nco_working_set import (
        read_working_set_identity,
        working_set_matches,
    )
    from app.services.standards.classification_standards import load_standard_for_matching

    conn = _live_conn()
    try:
        standards = _first_usable_standards(conn)
        if not standards:
            pytest.skip("no classification standards")
        row = standards[0]
        standard_id = int(row["id"])
        config_key = str(row.get("config_key") or "")
        load_standard_for_matching(conn, standard_id)
        identity = read_working_set_identity(conn)
        assert working_set_matches(conn, standard_id=standard_id, config_key=identity["config_key"])
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE nco_match_working_set SET db_host = %s WHERE id = 1",
                ("other-host",),
            )
        conn.commit()
        assert not working_set_matches(
            conn, standard_id=standard_id, config_key=identity["config_key"]
        )
        load_standard_for_matching(conn, standard_id)
        identity = read_working_set_identity(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE nco_match_working_set SET row_count = %s WHERE id = 1",
                (int(identity["row_count"]) + 1,),
            )
        conn.commit()
        assert not working_set_matches(
            conn, standard_id=standard_id, config_key=identity["config_key"]
        )
        load_standard_for_matching(conn, standard_id)
        identity = read_working_set_identity(conn)
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE nco_match_working_set SET content_hash = %s WHERE id = 1",
                ("deadbeef",),
            )
        conn.commit()
        assert not working_set_matches(
            conn, standard_id=standard_id, config_key=identity["config_key"]
        )
        count = load_standard_for_matching(conn, standard_id)
        assert count == identity["row_count"]
        assert working_set_matches(
            conn, standard_id=standard_id, config_key=read_working_set_identity(conn)["config_key"]
        )
        del config_key
    finally:
        conn.close()


def test_switching_nic_standards_reloads_and_keeps_warm_embedder():
    from app.services.classification import nco_embedder, nco_pipeline
    from app.services.classification.nco_working_set import read_working_set_identity
    from app.services.standards.classification_standards import load_standard_for_matching

    conn = _live_conn()
    try:
        by_key = {}
        for row in _first_usable_standards(conn):
            key = str(row.get("config_key") or "")
            if key in ("nic_2008", "nic_2025"):
                by_key[key] = row
        if "nic_2008" not in by_key or "nic_2025" not in by_key:
            pytest.skip("NIC 2008 and NIC 2025 are not both loaded")
        nco_embedder._EMBEDDER = object()
        warm = nco_embedder._EMBEDDER
        load_standard_for_matching(conn, int(by_key["nic_2008"]["id"]))
        nco_pipeline._INDEX_CACHE["index"] = {"docs": ["stale"]}
        count_2025 = load_standard_for_matching(conn, int(by_key["nic_2025"]["id"]))
        identity = read_working_set_identity(conn)
        assert int(identity["standard_id"]) == int(by_key["nic_2025"]["id"])
        assert identity["config_key"] == "nic_2025"
        assert count_2025 == identity["row_count"]
        assert nco_pipeline._INDEX_CACHE.get("index") is None
        assert nco_embedder._EMBEDDER is warm
    finally:
        conn.close()
        nco_embedder.clear_embedder()


def test_failed_reload_keeps_previous_working_set():
    from app.services.classification import nco_working_set
    from app.services.standards.classification_standards import (
        _reload_active_into_nco_table,
        load_standard_for_matching,
    )

    conn = _live_conn()
    try:
        standards = _first_usable_standards(conn)
        if not standards:
            pytest.skip("no classification standards")
        standard_id = int(standards[0]["id"])
        load_standard_for_matching(conn, standard_id)
        before = nco_working_set.read_working_set_identity(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT nco_code FROM nco_2015_codes ORDER BY nco_code")
            codes_before = [r[0] for r in cur.fetchall()]

        original = nco_working_set.write_working_set_identity

        def _boom(*args, **kwargs):
            raise RuntimeError("forced identity write failure")

        nco_working_set.write_working_set_identity = _boom
        try:
            with pytest.raises(RuntimeError, match="forced identity write failure"):
                _reload_active_into_nco_table(conn, standard_id)
        finally:
            nco_working_set.write_working_set_identity = original
        after = nco_working_set.read_working_set_identity(conn)
        with conn.cursor() as cur:
            cur.execute("SELECT nco_code FROM nco_2015_codes ORDER BY nco_code")
            codes_after = [r[0] for r in cur.fetchall()]
        assert after == before
        assert codes_after == codes_before
    finally:
        conn.close()


def test_replace_standard_content_invalidates_identity():
    import json
    import os

    from app.services.classification import nco_pipeline
    from app.services.classification.nco_working_set import read_working_set_identity
    from app.services.classification.standard_config import NIC_2008
    from app.services.standards import classification_standards as standards

    conn = _live_conn()
    original_csv = None
    nodes = None
    standard_id = None
    try:
        nic = next(
            (row for row in _first_usable_standards(conn) if str(row.get("config_key") or "") == "nic_2008"),
            None,
        )
        if not nic:
            pytest.skip("NIC 2008 is not loaded")
        standard_id = int(nic["id"])
        data_dir = standards._DATA_DIR
        concord = os.path.join(data_dir, NIC_2008.concordance_filename)
        node_path = os.path.join(data_dir, NIC_2008.hierarchy_nodes_filename)
        if not os.path.isfile(concord) or not os.path.isfile(node_path):
            pytest.skip("bundled NIC 2008 files are missing")
        with open(concord, "rb") as fh:
            original_csv = fh.read()
        nodes = standards._load_hierarchy_nodes_file(node_path, NIC_2008.id)
        report_path = os.path.join(data_dir, "nic_2008_validation_report.json")
        report = json.load(open(report_path, encoding="utf-8")) if os.path.isfile(report_path) else None
        standards.load_standard_for_matching(conn, standard_id)
        identity_before = read_working_set_identity(conn)
        assert identity_before is not None
        nco_pipeline._INDEX_CACHE["index"] = {"docs": ["stale"]}
        edited = original_csv.replace(b"Growing of wheat", b"Stage2 Edited Title", 1)
        assert edited != original_csv
        standards.replace_standard_content(
            conn,
            standard_id,
            csv_bytes=edited,
            config_key="nic_2008",
            hierarchy_nodes=nodes,
            validation_report=report,
        )
        identity_after = read_working_set_identity(conn)
        # Loaded catalogues reload after replace; identity is rewritten from the
        # new working-set rows. Unloaded catalogues clear identity instead.
        if identity_after is None:
            assert nco_pipeline._INDEX_CACHE.get("index") is None
        else:
            assert identity_after["content_hash"] != identity_before["content_hash"]
            assert nco_pipeline._INDEX_CACHE.get("index") is None
    finally:
        if original_csv is not None and standard_id is not None and nodes is not None:
            try:
                standards.replace_standard_content(
                    conn,
                    standard_id,
                    csv_bytes=original_csv,
                    config_key="nic_2008",
                    hierarchy_nodes=nodes,
                    validation_report=report,
                )
            except Exception:
                pass
        conn.close()

