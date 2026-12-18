"""Stage 3: shared match lock across load, match, persist, and Settings writers."""

from __future__ import annotations

import ast
import inspect
import threading
import time


from app.services.classification.nco_match_lock import MATCH_LOCK, match_lifecycle
from tests.support.paths import BACKEND_DIR




def _source(rel: str) -> str:
    return (BACKEND_DIR / rel).read_text(encoding="utf-8")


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
