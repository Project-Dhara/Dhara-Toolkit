"""Prebuilt NIC/NCO embedding indexes (load/persist; does not change ranking math)."""

from __future__ import annotations

import json

import numpy as np

from app.services.classification import nco_embedder as emb


def test_persist_and_load_occupation_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NCO_EMBEDDING_REVISION", raising=False)
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nic_2025")

    codes = ["0112", "011201"]
    vectors = np.asarray([[0.1, 0.2, 0.3], [0.4, 0.5, 0.6]], dtype=np.float32)
    path = emb.persist_prebuilt_occupation_embeddings(
        codes,
        vectors,
        titles=["Growing of rice", "Paddy"],
        standard_key="nic_2025",
        fingerprint="fp-nic-2025",
    )
    assert path is not None
    assert path.name == "nic_2025_index.npz"
    assert path.is_file()

    loaded = emb.load_prebuilt_occupation_embeddings(codes, fingerprint="fp-nic-2025")
    assert loaded is not None
    assert np.allclose(loaded, vectors)

    # Reorder request still aligns.
    loaded2 = emb.load_prebuilt_occupation_embeddings(
        list(reversed(codes)), fingerprint="fp-nic-2025"
    )
    assert loaded2 is not None
    assert np.allclose(loaded2[0], vectors[1])
    assert np.allclose(loaded2[1], vectors[0])


def test_persist_and_load_hierarchy_roundtrip(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NCO_EMBEDDING_REVISION", raising=False)
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nco_2015")

    keys = ["division:1", "group:11"]
    vectors = np.asarray([[1.0, 0.0], [0.0, 1.0]], dtype=np.float32)
    path = emb.persist_prebuilt_hierarchy_embeddings(
        keys, vectors, standard_key="nco_2015"
    )
    assert path is not None
    assert path.name == "nco_2015_hierarchy_index.npz"

    loaded = emb.load_prebuilt_hierarchy_embeddings(keys)
    assert loaded is not None
    assert np.allclose(loaded, vectors)


def test_mismatch_codes_ignored(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nic_2008")

    emb.persist_prebuilt_occupation_embeddings(
        ["a", "b"],
        np.asarray([[1.0], [2.0]], dtype=np.float32),
        standard_key="nic_2008",
        fingerprint="fp-nic-2008",
    )
    assert emb.load_prebuilt_occupation_embeddings(["a", "c"], fingerprint="fp-nic-2008") is None


def test_persist_disabled_writes_nothing(tmp_path, monkeypatch):
    monkeypatch.delenv("DHARA_PERSIST_EMBEDDING_INDEX", raising=False)
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nic_2025")
    path = emb.persist_prebuilt_occupation_embeddings(
        ["0112"], np.asarray([[0.1, 0.2]], dtype=np.float32)
    )
    assert path is None
    assert not list((tmp_path / "embedding_indexes").glob("*")) if (tmp_path / "embedding_indexes").exists() else True


def test_meta_json_written(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "google/embeddinggemma-300m")
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nco_2015")
    emb.persist_prebuilt_occupation_embeddings(
        ["7115"], np.asarray([[0.1, 0.2, 0.3]], dtype=np.float32)
    )
    meta_path = tmp_path / "embedding_indexes" / "nco_2015_index.meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    assert meta["standard_key"] == "nco_2015"
    assert meta["count"] == 1
