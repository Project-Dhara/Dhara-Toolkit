"""Stage 3: shared match lock across load, match, persist, and Settings writers."""

from __future__ import annotations

import ast
import inspect
import threading
import time
from pathlib import Path

import pytest

from app.services.classification.nco_match_lock import MATCH_LOCK, match_lifecycle


BACKEND = Path(__file__).resolve().parents[1]


def _source(rel: str) -> str:
    return (BACKEND / rel).read_text(encoding="utf-8")


def test_shared_lock_object_is_imported_everywhere():
    from app.services.classification import nco_embedder, nco_match_jobs, nco_matching
    from app.services.standards import classification_standards
    from app.api.routes import catalogue_standards

    modules = (
        nco_embedder,
        nco_match_jobs,
        nco_matching,
        classification_standards,
        catalogue_standards,
    )
    for mod in modules:
        src = inspect.getsource(mod)
        assert "MATCH_LOCK" in src, mod.__name__
        if mod is nco_embedder:
            continue
        tree = ast.parse(src)
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr == "RLock":
                    raise AssertionError(f"{mod.__name__} creates a second RLock")
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                if node.func.id == "RLock":
                    raise AssertionError(f"{mod.__name__} creates a second RLock")

    # Idle unload imports the same object rather than constructing a lock.
    assert "from app.services.classification.nco_match_lock import MATCH_LOCK" in inspect.getsource(
        nco_embedder._schedule_idle_unload
    )
    assert MATCH_LOCK is MATCH_LOCK


def test_only_one_match_rlock_definition():
    src = _source("app/services/classification/nco_match_lock.py")
    assert src.count("threading.RLock()") == 1
    for rel in (
        "app/api/routes/catalogue_standards.py",
        "app/services/classification/nco_match_jobs.py",
        "app/services/standards/classification_standards.py",
        "app/services/classification/nco_embedder.py",
        "app/services/classification/nco_matching.py",
    ):
        text = _source(rel)
        assert "threading.RLock()" not in text or rel.endswith("nco_embedder.py")
        if rel.endswith("nco_embedder.py"):
            # Embedder lock is the second lock in the required order, not a match lock.
            assert text.count("threading.RLock()") == 1
            assert "_EMBEDDER_LOCK = threading.RLock()" in text


def test_lifecycle_lock_blocks_second_reload_until_released():
    started = threading.Event()
    release = threading.Event()
    second_entered = threading.Event()
    order = []

    def first():
        with MATCH_LOCK:
            order.append("first-enter")
            started.set()
            release.wait(2)
            order.append("first-exit")

    def second():
        started.wait(2)
        from app.services.standards.classification_standards import load_standard_for_matching

        # Connection is unused because the lock is acquired before DB work fails;
        # a dummy object is enough to prove the wait.
        class _Conn:
            def cursor(self, cursor_factory=None):
                second_entered.set()
                raise RuntimeError("db should run only after the lock is free")

        try:
            load_standard_for_matching(_Conn(), 1)
        except Exception:
            order.append("second-ran")

    t1 = threading.Thread(target=first)
    t2 = threading.Thread(target=second)
    t1.start()
    t2.start()
    assert started.wait(2)
    time.sleep(0.15)
    assert not second_entered.is_set()
    release.set()
    t1.join(2)
    t2.join(2)
    assert second_entered.is_set()
    assert order == ["first-enter", "first-exit", "second-ran"]


def test_overlapping_match_calls_cannot_interleave():
    active = 0
    max_active = 0
    guard = threading.Lock()

    def worker():
        nonlocal active, max_active
        with MATCH_LOCK:
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.05)
            with guard:
                active -= 1

    threads = [threading.Thread(target=worker) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(2)
    assert max_active == 1


def test_settings_writers_wait_for_in_flight_suggest():
    from app.services.standards import classification_standards as standards

    class _Boom:
        def cursor(self, cursor_factory=None):
            raise RuntimeError("writer db")

    writers = (
        lambda: standards.select_standard(_Boom(), 1),
        lambda: standards.delete_standard(_Boom(), 1),
        lambda: standards.replace_standard_content(_Boom(), 1, csv_bytes=b"x"),
        lambda: standards.ensure_selected_loaded(_Boom()),
        lambda: standards.create_standard(_Boom(), name="Tmp", csv_bytes=b"x", select=False),
    )
    for fn in writers:
        started = threading.Event()
        release = threading.Event()
        writer_entered = threading.Event()

        def suggest():
            with match_lifecycle():
                started.set()
                release.wait(2)

        def writer():
            started.wait(2)
            try:
                fn()
            except Exception:
                pass
            writer_entered.set()

        t1 = threading.Thread(target=suggest)
        t2 = threading.Thread(target=writer)
        t1.start()
        t2.start()
        assert started.wait(2)
        time.sleep(0.12)
        assert not writer_entered.is_set()
        release.set()
        t1.join(2)
        t2.join(2)
        assert writer_entered.is_set()


def test_persist_key_isolation_ignores_later_global_key(tmp_path, monkeypatch):
    import numpy as np

    from app.services.classification import nco_embedder, nco_matching

    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    nco_matching.set_active_config_key("nic_2025")
    embeddings = np.ones((2, 4), dtype="float32")
    nco_embedder.persist_prebuilt_occupation_embeddings(
        ["01111", "01112"],
        embeddings,
        standard_key="nic_2008",
    )
    nco_matching.set_active_config_key("nic_2008")
    nco_embedder.persist_prebuilt_occupation_embeddings(
        ["01111", "01112", "01113"],
        np.ones((3, 4), dtype="float32"),
        standard_key="nic_2025",
    )
    index_dir = tmp_path / "embedding_indexes"
    assert (index_dir / "nic_2008_index.npz").is_file()
    assert (index_dir / "nic_2025_index.npz").is_file()
    loaded_2008 = np.load(index_dir / "nic_2008_index.npz", allow_pickle=True)
    loaded_2025 = np.load(index_dir / "nic_2025_index.npz", allow_pickle=True)
    assert list(loaded_2008["codes"]) == ["01111", "01112"]
    assert list(loaded_2025["codes"]) == ["01111", "01112", "01113"]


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


@pytest.mark.postgres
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


@pytest.mark.postgres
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
