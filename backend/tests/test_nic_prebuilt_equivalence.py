"""Prebuilt NIC indexes versus live encode: vectors and Suggest ordering."""

from __future__ import annotations

import os
from pathlib import Path

import numpy as np
import pytest

from app.services.classification import nco_matching as matching
from app.services.classification.nco_pipeline import (
    _hierarchy_docs,
    _nic_vector_fingerprint,
    build_index,
    clear_index_cache,
)
from app.services.standards.classification_standards import (
    _row_dicts_from_tuples,
    parse_concordance_csv,
)

ATOL = 1e-5
REPO = Path(__file__).resolve().parents[2]
MODEL_CANDIDATES = (
    REPO / "desktop" / "resources" / "win-x64" / "models" / "embeddinggemma-300m",
    Path(os.environ.get("NCO_EMBEDDING_MODEL") or ""),
)


def _model_dir() -> Path | None:
    for candidate in MODEL_CANDIDATES:
        if candidate and candidate.is_dir() and (candidate / "config.json").is_file():
            return candidate
    return None


def _rows(standard_key: str):
    name = "nic_2008_concordance.csv" if standard_key == "nic_2008" else "nic_2025_concordance.csv"
    path = REPO / "backend" / "data" / name
    return _row_dicts_from_tuples(parse_concordance_csv(path.read_bytes()))


def _require_model(monkeypatch):
    model = _model_dir()
    if model is None:
        pytest.skip("EmbeddingGemma model folder is not available")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "")
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", str(model))
    monkeypatch.setenv("NCO_EMBEDDING_FAMILY", "embeddinggemma")
    monkeypatch.setenv("NCO_EMBEDDING_REVISION", "57c266a740f537b4dc058e1b0cda161fd15afa75")
    monkeypatch.setenv("NCO_EMBEDDING_IDLE_SEC", "0")
    monkeypatch.setenv("NCO_EMBEDDING_MIN_RAM_MB", "1")
    from app.services.classification.nco_embedder import clear_embedder

    clear_embedder()
    return model


def _candidate_codes(result):
    return [str(item.get("code") or "") for item in (result or {}).get("candidates") or []]


@pytest.mark.slow
@pytest.mark.parametrize("standard_key", ["nic_2008", "nic_2025"])
def test_prebuilt_vectors_match_live_encode(tmp_path, monkeypatch, standard_key):
    model = _require_model(monkeypatch)
    rows = _rows(standard_key)
    matching.set_active_config_key(standard_key)
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path / "live"))
    monkeypatch.delenv("DHARA_PERSIST_EMBEDDING_INDEX", raising=False)
    monkeypatch.delenv("DHARA_EMBEDDING_INDEX_DIR", raising=False)
    from app.services.classification import nco_embedder as emb

    monkeypatch.setattr(emb, "prebuilt_index_path", lambda standard_key=None: None)
    monkeypatch.setattr(emb, "prebuilt_hierarchy_index_path", lambda standard_key=None: None)
    clear_index_cache()
    live = build_index(rows)
    if live.get("embeddings") is None:
        from app.services.classification.nco_embedder import retrieval_status

        raise AssertionError(f"live encode produced no embeddings: {retrieval_status()}")

    index_dir = tmp_path / "prebuilt"
    monkeypatch.setenv("DHARA_EMBEDDING_INDEX_DIR", str(index_dir))
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    from app.services.classification.nco_embedder import (
        persist_prebuilt_hierarchy_embeddings,
        persist_prebuilt_occupation_embeddings,
    )

    fingerprint = _nic_vector_fingerprint(rows)
    persist_prebuilt_occupation_embeddings(
        [doc["nco_code"] for doc in live["docs"]],
        live["embeddings"],
        standard_key=standard_key,
        fingerprint=fingerprint,
    )
    hier = live["hierarchy"]
    persist_prebuilt_hierarchy_embeddings(
        [f"{doc['level']}:{doc['code']}" for doc in hier["docs"]],
        hier["embeddings"],
        standard_key=standard_key,
        fingerprint=fingerprint,
    )

    monkeypatch.undo()
    _require_model(monkeypatch)
    matching.set_active_config_key(standard_key)
    monkeypatch.setenv("DHARA_EMBEDDING_INDEX_DIR", str(index_dir))
    encodes = {"n": 0}
    from app.services.classification import nco_embedder

    real_load = nco_embedder.load_embedder

    def _counting_load():
        model_obj = real_load()
        if model_obj is None or getattr(model_obj, "_dhara_counted", False):
            return model_obj
        original = model_obj.encode

        def _encode(texts, *args, **kwargs):
            if isinstance(texts, (list, tuple)) and len(texts) > 1:
                encodes["n"] += 1
            return original(texts, *args, **kwargs)

        model_obj.encode = _encode
        model_obj._dhara_counted = True
        return model_obj

    monkeypatch.setattr(nco_embedder, "load_embedder", _counting_load)
    clear_index_cache()
    loaded = build_index(rows)
    assert encodes["n"] == 0
    assert [doc["nco_code"] for doc in loaded["docs"]] == [doc["nco_code"] for doc in live["docs"]]
    assert [f"{doc['level']}:{doc['code']}" for doc in loaded["hierarchy"]["docs"]] == [
        f"{doc['level']}:{doc['code']}" for doc in live["hierarchy"]["docs"]
    ]
    assert np.allclose(loaded["embeddings"], live["embeddings"], atol=ATOL)
    assert np.allclose(loaded["hierarchy"]["embeddings"], live["hierarchy"]["embeddings"], atol=ATOL)
    del model


@pytest.mark.slow
@pytest.mark.parametrize("standard_key", ["nic_2008", "nic_2025"])
def test_suggest_matches_with_and_without_prebuilt(tmp_path, monkeypatch, standard_key):
    _require_model(monkeypatch)
    rows = _rows(standard_key)
    matching.set_active_config_key(standard_key)
    matching._CODES_CACHE = rows
    labels = [rows[0]["occupation_title"], rows[min(3, len(rows) - 1)]["occupation_title"]]

    monkeypatch.delenv("DHARA_PERSIST_EMBEDDING_INDEX", raising=False)
    monkeypatch.delenv("DHARA_EMBEDDING_INDEX_DIR", raising=False)
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path / "live-suggest"))
    from app.services.classification import nco_embedder as emb

    monkeypatch.setattr(emb, "prebuilt_index_path", lambda standard_key=None: None)
    monkeypatch.setattr(emb, "prebuilt_hierarchy_index_path", lambda standard_key=None: None)
    clear_index_cache()
    live_results = [
        matching.match_occupation(conn=object(), occupation_text=label, extractor=None)
        for label in labels
    ]

    live_index = build_index(rows)
    index_dir = tmp_path / "prebuilt-suggest"
    monkeypatch.setenv("DHARA_EMBEDDING_INDEX_DIR", str(index_dir))
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    from app.services.classification.nco_embedder import (
        persist_prebuilt_hierarchy_embeddings,
        persist_prebuilt_occupation_embeddings,
    )

    fingerprint = _nic_vector_fingerprint(rows)
    persist_prebuilt_occupation_embeddings(
        [doc["nco_code"] for doc in live_index["docs"]],
        np.array(live_index["embeddings"], copy=True),
        standard_key=standard_key,
        fingerprint=fingerprint,
    )
    persist_prebuilt_hierarchy_embeddings(
        [f"{doc['level']}:{doc['code']}" for doc in live_index["hierarchy"]["docs"]],
        np.array(live_index["hierarchy"]["embeddings"], copy=True),
        standard_key=standard_key,
        fingerprint=fingerprint,
    )
    monkeypatch.undo()
    _require_model(monkeypatch)
    matching.set_active_config_key(standard_key)
    monkeypatch.setenv("DHARA_EMBEDDING_INDEX_DIR", str(index_dir))
    clear_index_cache()
    matching._CODES_CACHE = rows
    prebuilt_results = [
        matching.match_occupation(conn=object(), occupation_text=label, extractor=None)
        for label in labels
    ]

    for live, prebuilt in zip(live_results, prebuilt_results):
        assert live is not None and prebuilt is not None
        assert live.get("code") == prebuilt.get("code")
        assert live.get("level") == prebuilt.get("level")
        assert live.get("score") == prebuilt.get("score")
        live_cands = live.get("candidates") or []
        pre_cands = prebuilt.get("candidates") or []
        assert _candidate_codes(live) == _candidate_codes(prebuilt)
        for left, right in zip(live_cands, pre_cands):
            assert abs(float(left.get("score") or 0) - float(right.get("score") or 0)) <= ATOL
            assert left.get("level") == right.get("level")
