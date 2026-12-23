"""Match lock against a live database: Settings replace during Suggest, cold vs warm Suggest.

The lock tests that need no database are in tests/unit/classification/nco/test_match_serialization.py.
"""

from __future__ import annotations

import threading
import time

import pytest

from app.services.classification.nco_match_lock import match_lifecycle

pytestmark = pytest.mark.postgres


def _live_conn():
    from app.db.psycopg import get_connection

    try:
        return get_connection()
    except Exception as exc:
        pytest.skip(f"postgres unavailable: {exc}")


def _usable(conn):
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT id, config_key FROM classification_standards
             WHERE COALESCE(activation_blocked, FALSE) = FALSE
             ORDER BY id
            """
        )
        return [
            {"id": row[0], "config_key": row[1]} if not isinstance(row, dict) else row
            for row in cur.fetchall()
        ]


class _FakeEmbedder:
    def encode(self, texts, normalize_embeddings=True, show_progress_bar=False):
        import numpy as np

        out = []
        for text in texts:
            seed = abs(hash(str(text))) % (2**32)
            rng = np.random.default_rng(seed)
            vec = rng.normal(size=16).astype("float32")
            norm = float(np.linalg.norm(vec) or 1.0)
            out.append(vec / norm)
        return np.asarray(out, dtype="float32")


def _match_payload(matches):
    compact = {}
    for label, row in (matches or {}).items():
        compact[label] = {
            "code": row.get("code"),
            "title": row.get("title"),
            "status": row.get("status"),
            "confidence": row.get("confidence"),
            "auto_fill": row.get("auto_fill"),
            "ambiguous": row.get("ambiguous"),
            "candidates": [
                {"code": c.get("code"), "title": c.get("title"), "score": c.get("score")}
                for c in (row.get("candidates") or [])
            ],
            "alternatives": [
                {"code": c.get("code"), "title": c.get("title")}
                for c in (row.get("alternatives") or [])
            ],
        }
    return compact


def test_settings_replace_during_suggest_keeps_one_catalogue(monkeypatch):
    import json
    import os

    from app.services.classification.standard_config import NIC_2008
    from app.services.standards import classification_standards as standards

    conn = _live_conn()
    restore_csv = None
    nodes = None
    standard_id = None
    try:
        nic = next((row for row in _usable(conn) if row.get("config_key") == "nic_2008"), None)
        if not nic:
            pytest.skip("NIC 2008 missing")
        standard_id = int(nic["id"])
        concord = os.path.join(standards._DATA_DIR, NIC_2008.concordance_filename)
        node_path = os.path.join(standards._DATA_DIR, NIC_2008.hierarchy_nodes_filename)
        with open(concord, "rb") as fh:
            restore_csv = fh.read()
        nodes = standards._load_hierarchy_nodes_file(node_path, NIC_2008.id)
        report_path = os.path.join(standards._DATA_DIR, "nic_2008_validation_report.json")
        report = json.load(open(report_path, encoding="utf-8")) if os.path.isfile(report_path) else None
        standards.load_standard_for_matching(conn, standard_id)
        with conn.cursor() as cur:
            cur.execute(
                "SELECT occupation_title FROM nco_2015_codes WHERE nco_code = %s",
                ("01111",),
            )
            original_title = cur.fetchone()[0]

        seen = []
        release = threading.Event()
        started = threading.Event()

        def suggest():
            suggest_conn = _live_conn()
            try:
                with match_lifecycle():
                    standards.load_standard_for_matching(suggest_conn, standard_id)
                    with suggest_conn.cursor() as cur:
                        cur.execute(
                            "SELECT occupation_title FROM nco_2015_codes WHERE nco_code = %s",
                            ("01111",),
                        )
                        seen.append(cur.fetchone()[0])
                    started.set()
                    release.wait(3)
                    with suggest_conn.cursor() as cur:
                        cur.execute(
                            "SELECT occupation_title FROM nco_2015_codes WHERE nco_code = %s",
                            ("01111",),
                        )
                        seen.append(cur.fetchone()[0])
            finally:
                suggest_conn.close()

        def replace():
            started.wait(3)
            edited = restore_csv.replace(b"Growing of wheat", b"Stage3 Edited Title", 1)
            replace_conn = _live_conn()
            try:
                standards.replace_standard_content(
                    replace_conn,
                    standard_id,
                    csv_bytes=edited,
                    config_key="nic_2008",
                    hierarchy_nodes=nodes,
                    validation_report=report,
                )
            finally:
                replace_conn.close()

        t1 = threading.Thread(target=suggest)
        t2 = threading.Thread(target=replace)
        t1.start()
        t2.start()
        assert started.wait(3)
        time.sleep(0.2)
        assert seen == [original_title]
        release.set()
        t1.join(10)
        t2.join(20)
        assert seen[0] == seen[1] == original_title
        with conn.cursor() as cur:
            cur.execute(
                "SELECT occupation_title FROM nco_2015_codes WHERE nco_code = %s",
                ("01111",),
            )
            after = cur.fetchone()[0]
        assert after == "Stage3 Edited Title"
    finally:
        if restore_csv is not None and standard_id is not None and nodes is not None:
            try:
                standards.replace_standard_content(
                    conn,
                    standard_id,
                    csv_bytes=restore_csv,
                    config_key="nic_2008",
                    hierarchy_nodes=nodes,
                    validation_report=report,
                )
            except Exception:
                pass
        conn.close()


def test_golden_cold_and_warm_suggest_are_identical(monkeypatch):
    from app.services.classification import nco_embedder, nco_matching, nco_pipeline
    from app.services.classification.nco_embedder import retrieval_status
    from app.services.standards.classification_standards import load_standard_for_matching

    conn = _live_conn()
    try:
        by_key = {row["config_key"]: row for row in _usable(conn)}
        if "nic_2008" not in by_key or "nic_2025" not in by_key:
            pytest.skip("NIC catalogues missing")
        fake = _FakeEmbedder()
        monkeypatch.setattr(nco_embedder, "load_embedder", lambda: fake)
        monkeypatch.setattr(nco_pipeline, "_load_embedder", lambda: fake)
        labels = ["Growing of wheat", "Growing of rice"]

        def run_once():
            nco_matching.clear_codes_cache()
            nco_pipeline.clear_index_cache()
            load_standard_for_matching(conn, int(by_key["nic_2008"]["id"]))
            matches = nco_matching.match_occupations(conn, labels)
            return _match_payload(matches), retrieval_status()

        nco_embedder.clear_embedder()
        cold_matches, cold_status = run_once()
        load_standard_for_matching(conn, int(by_key["nic_2025"]["id"]))
        nco_matching.match_occupations(conn, ["Growing of wheat"])
        warm_matches, warm_status = run_once()
        assert cold_matches == warm_matches
        assert cold_status.get("retrieval_mode") == warm_status.get("retrieval_mode")
    finally:
        conn.close()
        nco_embedder.clear_embedder()
        nco_matching.clear_codes_cache()
        nco_pipeline.clear_index_cache()
