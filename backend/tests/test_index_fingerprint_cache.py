"""Fingerprint identity, multi-standard index cache, and NIC prebuilt acceptance."""

from __future__ import annotations

import importlib.util
import json
import shutil
from pathlib import Path

import numpy as np
import pytest

from app.services.classification import nco_embedder as emb
from app.services.classification import nco_matching as matching
from app.services.classification import nco_pipeline as pipe
from app.services.classification.nco_embedder import INDEX_PREPROCESS_VERSION


def _row(**overrides):
    base = {
        "nco_code": "01111",
        "occupation_title": "Growing of wheat",
        "division_code": "A",
        "division_title": "Agriculture, forestry and fishing",
        "subdivision_code": "01",
        "subdivision_title": "Crop and animal production, hunting and related service activities",
        "group_code": "011",
        "group_title": "Growing of non-perennial crops",
        "family_code": "0111",
        "family_title": "Growing of cereals (except rice), leguminous crops and oil seeds",
    }
    base.update(overrides)
    return base


@pytest.fixture(autouse=True)
def _reset_cache_and_standard():
    pipe.clear_index_cache()
    matching.set_active_config_key("nco_2015")
    matching.clear_codes_cache()
    yield
    pipe.clear_index_cache()
    matching.set_active_config_key("nco_2015")
    matching.clear_codes_cache()


def test_golden_leaf_and_hierarchy_search_text_locked_to_preprocess_version():
    assert INDEX_PREPROCESS_VERSION == "1"
    row = _row()
    assert pipe._leaf_search_text(row) == (
        "Growing of wheat | Growing of cereals (except rice), leguminous crops and oil seeds | "
        "Growing of non-perennial crops | Crop and animal production, hunting and related service activities | "
        "Agriculture, forestry and fishing"
    )
    hier = { (doc["level"], doc["code"]): doc["search_text"] for doc in pipe._hierarchy_docs([row]) }
    assert hier[("division", "A")] == "Agriculture, forestry and fishing"
    assert hier[("subdivision", "01")] == (
        "Agriculture, forestry and fishing | Crop and animal production, hunting and related service activities"
    )
    assert hier[("group", "011")] == (
        "Agriculture, forestry and fishing | Crop and animal production, hunting and related service activities | "
        "Growing of non-perennial crops"
    )
    assert hier[("family", "0111")] == (
        "Agriculture, forestry and fishing | Crop and animal production, hunting and related service activities | "
        "Growing of non-perennial crops | Growing of cereals (except rice), leguminous crops and oil seeds"
    )


def test_unchanged_inputs_hit_and_restore_paired_context():
    rows = [_row(), _row(nco_code="01112", occupation_title="Growing of maize")]
    first = pipe.get_index(rows)
    second = pipe.get_index(rows)
    assert second is first
    entry = pipe._INDEX_CACHE[pipe._cache_standard_key()]
    assert entry["leaf_docs"] is first["docs"]
    assert entry["leaf_codes"] == [doc["nco_code"] for doc in first["docs"]]
    assert entry["hierarchy"] is first["hierarchy"]
    assert entry["hierarchy_docs"] is first["hierarchy"]["docs"]
    assert entry["hierarchy_keys"] == [
        f"{doc['level']}:{doc['code']}" for doc in first["hierarchy"]["docs"]
    ]


def test_negative_fingerprint_suite_misses_on_one_changed_input(monkeypatch):
    rows = [_row()]
    aliases = [{"normalized_alias": "wheat farming", "nco_code": "01111", "alias_text": "wheat farming"}]
    baseline = pipe._index_content_hash(rows, aliases)

    matching.set_active_config_key("nic_2008")
    assert pipe._index_content_hash(rows, aliases) != baseline
    matching.set_active_config_key("nco_2015")

    assert pipe._index_content_hash([_row(occupation_title="Growing of rice")], aliases) != baseline
    assert pipe._index_content_hash([_row(family_code="0112")], aliases) != baseline
    assert pipe._index_content_hash([_row(), _row(nco_code="01112", occupation_title="Growing of maize")], aliases) != baseline
    swapped = [_row(nco_code="01112", occupation_title="Growing of maize"), _row()]
    assert pipe._index_content_hash(swapped, aliases) != baseline
    assert pipe._index_content_hash(rows, aliases + [{"normalized_alias": "wheat", "nco_code": "01111"}]) != baseline

    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "other-model")
    assert pipe._index_content_hash(rows, aliases) != baseline
    monkeypatch.delenv("NCO_EMBEDDING_MODEL", raising=False)

    monkeypatch.setenv("NCO_EMBEDDING_REVISION", "rev-changed")
    assert pipe._index_content_hash(rows, aliases) != baseline
    monkeypatch.delenv("NCO_EMBEDDING_REVISION", raising=False)

    monkeypatch.setenv("NCO_EMBEDDING_FAMILY", "bge")
    assert pipe._index_content_hash(rows, aliases) != baseline
    monkeypatch.delenv("NCO_EMBEDDING_FAMILY", raising=False)

    monkeypatch.setattr(emb, "effective_max_seq_length", lambda: 128)
    assert pipe._index_content_hash(rows, aliases) != baseline
    monkeypatch.setattr(emb, "effective_max_seq_length", lambda: None)

    monkeypatch.setattr(emb, "embedding_dtype_name", lambda: "float16")
    assert pipe._index_content_hash(rows, aliases) != baseline
    monkeypatch.setattr(emb, "embedding_dtype_name", lambda: "float32")

    monkeypatch.setattr(emb, "embedding_truncate_dim", lambda: 256)
    assert pipe._index_content_hash(rows, aliases) != baseline
    monkeypatch.setattr(emb, "embedding_truncate_dim", lambda: None)

    monkeypatch.setattr(emb, "INDEX_PREPROCESS_VERSION", "changed")
    assert pipe._index_content_hash(rows, aliases) != baseline


def test_preprocess_and_truncation_identity_change_fingerprint(monkeypatch):
    rows = [_row()]
    baseline = pipe._index_content_hash(rows)
    original = emb.embedding_config_fingerprint

    def _changed(**updates):
        payload = original()
        payload.update(updates)
        return payload

    monkeypatch.setattr(emb, "embedding_config_fingerprint", lambda: _changed(preprocess_version="2"))
    assert pipe._index_content_hash(rows) != baseline
    monkeypatch.setattr(emb, "embedding_config_fingerprint", lambda: _changed(truncation=True, max_seq_length=32))
    assert pipe._index_content_hash(rows) != baseline
    monkeypatch.setattr(emb, "embedding_config_fingerprint", original)
    assert pipe._index_content_hash(rows) == baseline


def test_alias_and_parent_change_cause_cache_miss():
    rows = [_row()]
    first = pipe.get_index(rows)
    aliased = pipe.get_index(rows, extra_aliases=[{"normalized_alias": "wheat", "nco_code": "01111"}])
    assert aliased is not first
    parent_changed = pipe.get_index([_row(family_title="Changed family")])
    assert parent_changed is not aliased


def test_standard_switch_reuses_previous_entry():
    nco_rows = [_row(nco_code="2512.0100", occupation_title="Software Developer")]
    nic_rows = [_row()]
    matching.set_active_config_key("nco_2015")
    nco_index = pipe.get_index(nco_rows)
    matching.set_active_config_key("nic_2025")
    nic_index = pipe.get_index(nic_rows)
    matching.set_active_config_key("nco_2015")
    assert pipe.get_index(nco_rows) is nco_index
    matching.set_active_config_key("nic_2008")
    nic_2008 = pipe.get_index(nic_rows)
    matching.set_active_config_key("nic_2025")
    assert pipe.get_index(nic_rows) is nic_index
    matching.set_active_config_key("nic_2008")
    assert pipe.get_index(nic_rows) is nic_2008


def test_replace_nic_2025_keeps_nco_and_nic_2008(monkeypatch):
    matching.set_active_config_key("nco_2015")
    nco_index = pipe.get_index([_row(nco_code="2512.0100", occupation_title="Software Developer")])
    matching.set_active_config_key("nic_2008")
    nic_2008 = pipe.get_index([_row()])
    matching.set_active_config_key("nic_2025")
    old_2025 = pipe.get_index([_row(occupation_title="Growing of wheat")])
    replaced = pipe.get_index([_row(occupation_title="Stage2 Edited Title")])
    assert replaced is not old_2025
    assert "nco_2015" in pipe._INDEX_CACHE
    assert "nic_2008" in pipe._INDEX_CACHE
    assert pipe._INDEX_CACHE["nco_2015"]["index"] is nco_index
    assert pipe._INDEX_CACHE["nic_2008"]["index"] is nic_2008
    assert pipe._INDEX_CACHE["nic_2025"]["index"] is replaced


def test_four_fingerprints_evict_lru(monkeypatch):
    keys = ["std_a", "std_b", "std_c", "std_d"]
    built = {}
    for key in keys:
        monkeypatch.setattr(pipe, "_cache_standard_key", lambda key=key: key)
        built[key] = pipe.get_index([_row(nco_code=key, occupation_title=f"Title {key}")])
    assert "std_a" not in pipe._INDEX_CACHE
    assert set(pipe._INDEX_CACHE) == {"std_b", "std_c", "std_d"}


def test_clear_index_cache_removes_every_entry_and_keeps_embedder(monkeypatch):
    warm = object()
    emb._EMBEDDER = warm
    matching.set_active_config_key("nco_2015")
    pipe.get_index([_row(nco_code="2512.0100", occupation_title="Software Developer")])
    matching.set_active_config_key("nic_2008")
    pipe.get_index([_row()])
    pipe.clear_index_cache()
    assert pipe._INDEX_CACHE == {}
    assert emb._EMBEDDER is warm
    emb.clear_embedder()


def test_clear_codes_cache_does_not_wipe_index_map():
    matching.set_active_config_key("nic_2008")
    index = pipe.get_index([_row()])
    matching.clear_codes_cache()
    assert pipe._INDEX_CACHE["nic_2008"]["index"] is index
    assert matching._CODES_CACHE is None
    assert matching._HIERARCHY_REGISTRY is None


def test_partial_build_is_not_cached(monkeypatch):
    monkeypatch.setattr(pipe, "build_index", lambda rows, extra_aliases=None: {"docs": []})
    result = pipe.get_index([_row()])
    assert result == {"docs": []}
    assert pipe._INDEX_CACHE == {}


def test_failed_build_is_not_cached(monkeypatch):
    def _boom(rows, extra_aliases=None):
        raise RuntimeError("partial build")

    monkeypatch.setattr(pipe, "build_index", _boom)
    with pytest.raises(RuntimeError, match="partial build"):
        pipe.get_index([_row()])
    assert pipe._INDEX_CACHE == {}


def test_cached_numpy_embeddings_are_read_only(monkeypatch):
    vectors = np.asarray([[0.1, 0.2], [0.3, 0.4]], dtype=np.float32)

    def _fake_build(rows, extra_aliases=None):
        return {
            "docs": [{"nco_code": "01111"}],
            "embeddings": vectors,
            "hierarchy": {
                "docs": [{"level": "family", "code": "0111"}],
                "embeddings": vectors.copy(),
            },
        }

    monkeypatch.setattr(pipe, "build_index", _fake_build)
    index = pipe.get_index([_row()])
    assert index["embeddings"].flags.writeable is False
    assert index["hierarchy"]["embeddings"].flags.writeable is False


def test_nic_prebuilt_rejects_replaced_row_and_library_mismatch(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matching.set_active_config_key("nic_2025")
    rows = [_row()]
    fingerprint = pipe._nic_vector_fingerprint(rows)
    codes = ["01111"]
    vectors = np.asarray([[0.1, 0.2, 0.3]], dtype=np.float32)
    emb.persist_prebuilt_occupation_embeddings(
        codes, vectors, standard_key="nic_2025", fingerprint=fingerprint
    )
    assert emb.load_prebuilt_occupation_embeddings(
        codes, fingerprint=fingerprint, standard_key="nic_2025"
    ) is not None

    replaced = pipe._nic_vector_fingerprint([_row(occupation_title="Replaced title")])
    assert emb.load_prebuilt_occupation_embeddings(
        codes, fingerprint=replaced, standard_key="nic_2025"
    ) is None

    monkeypatch.setattr(
        emb,
        "runtime_library_versions",
        lambda: {"sentence_transformers": "0.0.0", "torch": "0.0.0"},
    )
    assert emb.load_prebuilt_occupation_embeddings(
        codes, fingerprint=fingerprint, standard_key="nic_2025"
    ) is None


def test_legacy_nco_file_loads_without_nic_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("NCO_EMBEDDING_REVISION", raising=False)
    matching.set_active_config_key("nco_2015")
    codes = ["2512.0100"]
    vectors = np.asarray([[0.5, 0.25]], dtype=np.float32)
    path = emb.persist_prebuilt_occupation_embeddings(
        codes, vectors, standard_key="nco_2015"
    )
    assert path is not None
    loaded = emb.load_prebuilt_occupation_embeddings(codes, standard_key="nco_2015")
    assert loaded is not None
    assert np.allclose(loaded, vectors)


def _bundled_model_dir() -> Path:
    return Path(__file__).resolve().parents[2] / "desktop" / "resources" / "win-x64" / "models" / "embeddinggemma-300m"


def _pin_bundled_embedding_env(model: Path) -> None:
    os_mod = __import__("os")
    os_mod.environ["NCO_EMBEDDING_MODEL"] = str(model)
    os_mod.environ["NCO_EMBEDDING_FAMILY"] = "embeddinggemma"
    os_mod.environ["NCO_EMBEDDING_REVISION"] = "57c266a740f537b4dc058e1b0cda161fd15afa75"


def _runtime_shaped_rows(rows):
    shaped = []
    for row in reversed(rows):
        item = {}
        for key, value in row.items():
            item[key] = "" if value is None else value
        shaped.append(item)
    return shaped


def test_installer_nic_verify_uses_vector_fingerprint():
    script = Path(__file__).resolve().parents[2] / "desktop" / "scripts" / "verify_nic_prebuilt_indexes.py"
    source = script.read_text(encoding="utf-8")
    assert "_nic_vector_fingerprint" in source
    assert "_index_content_hash" not in source


def test_bundled_nic_files_load_when_present():
    model = _bundled_model_dir()
    if not (model / "nic_2025_index.npz").is_file():
        pytest.skip("bundled NIC indexes are not present")
    from app.services.standards.classification_standards import (
        _row_dicts_from_tuples,
        parse_concordance_csv,
    )

    _pin_bundled_embedding_env(model)
    data = Path(__file__).resolve().parents[1] / "data" / "nic_2025_concordance.csv"
    rows = _row_dicts_from_tuples(parse_concordance_csv(data.read_bytes()))
    runtime_rows = _runtime_shaped_rows(rows)
    matching.set_active_config_key("nic_2025")
    fingerprint = pipe._nic_vector_fingerprint(rows)
    assert fingerprint == pipe._nic_vector_fingerprint(runtime_rows)
    codes = [str(row["nco_code"]) for row in runtime_rows if row.get("nco_code") and row.get("occupation_title")]
    loaded = emb.load_prebuilt_occupation_embeddings(
        codes, fingerprint=fingerprint, standard_key="nic_2025"
    )
    assert loaded is not None
    assert loaded.shape[0] == len(codes)
    hier_keys = [f"{doc['level']}:{doc['code']}" for doc in pipe._hierarchy_docs(runtime_rows)]
    loaded_hier = emb.load_prebuilt_hierarchy_embeddings(
        hier_keys, fingerprint=fingerprint, standard_key="nic_2025"
    )
    assert loaded_hier is not None
    assert loaded_hier.shape[0] == len(hier_keys)


def test_missing_prebuilt_files_fall_back(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matching.set_active_config_key("nic_2008")
    assert emb.load_prebuilt_occupation_embeddings(["01111"], fingerprint="x", standard_key="nic_2008") is None
    assert emb.load_prebuilt_hierarchy_embeddings(["family:0111"], fingerprint="x", standard_key="nic_2008") is None


def test_switch_does_not_reuse_other_standard_documents():
    matching.set_active_config_key("nic_2008")
    index_2008 = pipe.get_index([_row(occupation_title="NIC 2008 wheat")])
    matching.set_active_config_key("nic_2025")
    matching.clear_codes_cache()
    index_2025 = pipe.get_index([_row(occupation_title="NIC 2025 wheat")])
    assert index_2025 is not index_2008
    assert index_2025["docs"][0]["title"] == "NIC 2025 wheat"
    assert index_2008["docs"][0]["title"] == "NIC 2008 wheat"
    matching.set_active_config_key("nic_2025")
    assert pipe.get_index([_row(occupation_title="NIC 2025 wheat")]) is index_2025


def _runtime_row(row):
    shaped = {}
    for key, value in row.items():
        shaped[key] = "" if value is None else value
    return shaped


def test_nic_vector_fingerprint_matches_installer_and_runtime_rows():
    matching.set_active_config_key("nic_2008")
    csv_rows = [
        _row(subdivision_title=None, group_title=""),
        _row(nco_code="01112", occupation_title="Growing of maize", family_title=None),
    ]
    runtime_rows = [_runtime_row(row) for row in reversed(csv_rows)]
    aliases = [{"normalized_alias": "wheat farming", "nco_code": "01111"}]
    assert pipe._nic_vector_fingerprint(csv_rows) == pipe._nic_vector_fingerprint(runtime_rows)
    assert pipe._nic_vector_fingerprint(csv_rows) == pipe._nic_vector_fingerprint(list(csv_rows))
    assert pipe._index_content_hash(csv_rows, aliases) != pipe._index_content_hash(runtime_rows, aliases)
    assert pipe._index_content_hash(csv_rows, []) != pipe._index_content_hash(csv_rows, aliases)


def test_nic_vector_fingerprint_changes_when_embedding_inputs_change(monkeypatch):
    matching.set_active_config_key("nic_2025")
    rows = [_row()]
    baseline = pipe._nic_vector_fingerprint(rows)
    assert pipe._nic_vector_fingerprint([_row(occupation_title="Growing of rice")]) != baseline
    assert pipe._nic_vector_fingerprint([_row(family_title="Changed family")]) != baseline
    matching.set_active_config_key("nic_2008")
    assert pipe._nic_vector_fingerprint(rows) != baseline
    matching.set_active_config_key("nic_2025")
    monkeypatch.setenv("NCO_EMBEDDING_REVISION", "rev-changed")
    assert pipe._nic_vector_fingerprint(rows) != baseline
    monkeypatch.delenv("NCO_EMBEDDING_REVISION", raising=False)
    monkeypatch.setattr(emb, "INDEX_PREPROCESS_VERSION", "changed")
    assert pipe._nic_vector_fingerprint(rows) != baseline


def test_alias_change_keeps_nic_vector_fingerprint_and_updates_matching_index():
    matching.set_active_config_key("nic_2008")
    rows = [_row()]
    first_alias = [{"normalized_alias": "wheat farming", "nco_code": "01111", "alias_text": "wheat farming"}]
    second_alias = [{"normalized_alias": "cereal crop", "nco_code": "01111", "alias_text": "cereal crop"}]
    assert pipe._nic_vector_fingerprint(rows) == pipe._nic_vector_fingerprint(rows)
    first = pipe.get_index(rows, extra_aliases=first_alias)
    second = pipe.get_index(rows, extra_aliases=second_alias)
    assert second is not first
    assert "wheat farming" in first["alias_to_idx"]
    assert "cereal crop" in second["alias_to_idx"]
    assert "wheat farming" not in second["alias_to_idx"]


def test_reordered_nic_rows_realign_prebuilt_vectors(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matching.set_active_config_key("nic_2008")
    rows = [_row(), _row(nco_code="01112", occupation_title="Growing of maize")]
    fingerprint = pipe._nic_vector_fingerprint(rows)
    codes = ["01111", "01112"]
    vectors = np.asarray([[0.1, 0.2], [0.3, 0.4]], dtype=np.float32)
    emb.persist_prebuilt_occupation_embeddings(
        codes, vectors, standard_key="nic_2008", fingerprint=fingerprint
    )
    loaded = emb.load_prebuilt_occupation_embeddings(
        ["01112", "01111"],
        fingerprint=pipe._nic_vector_fingerprint(list(reversed(rows))),
        standard_key="nic_2008",
    )
    assert loaded is not None
    assert np.allclose(loaded, np.asarray([[0.3, 0.4], [0.1, 0.2]], dtype=np.float32))

    hier_docs = pipe._hierarchy_docs(rows)
    hier_keys = [f"{doc['level']}:{doc['code']}" for doc in hier_docs]
    hier_vectors = np.arange(len(hier_keys) * 2, dtype=np.float32).reshape(len(hier_keys), 2)
    emb.persist_prebuilt_hierarchy_embeddings(
        hier_keys, hier_vectors, standard_key="nic_2008", fingerprint=fingerprint
    )
    reversed_keys = [f"{doc['level']}:{doc['code']}" for doc in pipe._hierarchy_docs(list(reversed(rows)))]
    loaded_hier = emb.load_prebuilt_hierarchy_embeddings(
        reversed_keys,
        fingerprint=pipe._nic_vector_fingerprint(list(reversed(rows))),
        standard_key="nic_2008",
    )
    assert loaded_hier is not None
    by_key = {key: hier_vectors[idx] for idx, key in enumerate(hier_keys)}
    assert np.allclose(loaded_hier, np.asarray([by_key[key] for key in reversed_keys], dtype=np.float32))


def test_nic_2008_index_is_not_loaded_for_nic_2025(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matching.set_active_config_key("nic_2008")
    fingerprint = pipe._nic_vector_fingerprint([_row()])
    emb.persist_prebuilt_occupation_embeddings(
        ["01111"],
        np.asarray([[0.1, 0.2]], dtype=np.float32),
        standard_key="nic_2008",
        fingerprint=fingerprint,
    )
    matching.set_active_config_key("nic_2025")
    loaded = emb.load_prebuilt_occupation_embeddings(
        ["01111"],
        fingerprint=pipe._nic_vector_fingerprint([_row()]),
        standard_key="nic_2025",
    )
    # A NIC 2008 file must not be served as NIC 2025. A separately bundled
    # NIC 2025 file, when present, is a different catalogue and is also refused
    # for this one-row fingerprint.
    assert loaded is None


def test_changed_nic_title_falls_back_from_prebuilt(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matching.set_active_config_key("nic_2025")
    rows = [_row()]
    emb.persist_prebuilt_occupation_embeddings(
        ["01111"],
        np.asarray([[0.5, 0.25]], dtype=np.float32),
        standard_key="nic_2025",
        fingerprint=pipe._nic_vector_fingerprint(rows),
    )
    changed = [_row(occupation_title="Growing of rice")]
    assert emb.load_prebuilt_occupation_embeddings(
        ["01111"],
        fingerprint=pipe._nic_vector_fingerprint(changed),
        standard_key="nic_2025",
    ) is None


def test_incompatible_nic_catalogue_falls_back_to_live_encode(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    matching.set_active_config_key("nic_2008")
    rows = [_row()]
    fingerprint = pipe._nic_vector_fingerprint(rows)
    emb.persist_prebuilt_occupation_embeddings(
        ["01111"],
        np.asarray([[0.1, 0.2]], dtype=np.float32),
        standard_key="nic_2008",
        fingerprint=fingerprint,
    )
    hier_docs = pipe._hierarchy_docs(rows)
    hier_keys = [f"{doc['level']}:{doc['code']}" for doc in hier_docs]
    emb.persist_prebuilt_hierarchy_embeddings(
        hier_keys,
        np.ones((len(hier_keys), 2), dtype=np.float32),
        standard_key="nic_2008",
        fingerprint=fingerprint,
    )
    encodes = {"n": 0}

    class _FakeEmbedder:
        def encode(self, texts, **_kwargs):
            encodes["n"] += 1
            return np.full((len(list(texts)), 2), 0.5, dtype=np.float32)

    monkeypatch.setattr(pipe, "_load_embedder", lambda: _FakeEmbedder())
    changed = [_row(occupation_title="Growing of rice")]
    index = pipe.build_index(changed)
    assert encodes["n"] >= 1
    assert index["embeddings"] is not None
    assert np.allclose(index["embeddings"], np.asarray([[0.5, 0.5]], dtype=np.float32))
    assert index["hierarchy"]["embeddings"] is not None


def test_alias_change_suggest_matches_fresh_index(monkeypatch):
    matching.set_active_config_key("nic_2008")
    rows = [_row(), _row(nco_code="01112", occupation_title="Growing of maize")]
    current = {
        "aliases": [{"normalized_alias": "gold grain", "nco_code": "01111", "alias_text": "gold grain"}]
    }
    monkeypatch.setattr(matching, "_load_all_codes", lambda conn: rows)
    monkeypatch.setattr(pipe, "load_enrichment_aliases", lambda conn: list(current["aliases"]))
    pipe.clear_index_cache()
    first = matching.match_occupation(object(), "gold grain")
    assert first is not None
    assert first.get("code") == "01111"

    current["aliases"] = [
        {"normalized_alias": "yellow cob", "nco_code": "01112", "alias_text": "yellow cob"}
    ]
    updated = matching.match_occupation(object(), "yellow cob")
    pipe.clear_index_cache()
    fresh = matching.match_occupation(object(), "yellow cob")
    assert updated is not None and fresh is not None
    assert updated.get("code") == fresh.get("code") == "01112"
    assert updated.get("level") == fresh.get("level")
    assert updated.get("score") == fresh.get("score")
    assert [item.get("code") for item in updated.get("candidates") or []] == [
        item.get("code") for item in fresh.get("candidates") or []
    ]


def test_restamp_keeps_embedding_arrays_and_updates_fingerprint(tmp_path, monkeypatch):
    model = _bundled_model_dir()
    if not (model / "nic_2008_index.npz").is_file():
        pytest.skip("bundled NIC indexes are not present")
    script = Path(__file__).resolve().parents[2] / "desktop" / "scripts" / "bundle_nic_embedding_indexes.py"
    spec = importlib.util.spec_from_file_location("bundle_nic_embedding_indexes", script)
    bundle = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(bundle)

    copied = tmp_path / "model"
    copied.mkdir()
    before = {}
    for name in (
        "nic_2008_index.npz",
        "nic_2008_hierarchy_index.npz",
        "nic_2008_index.meta.json",
        "nic_2025_index.npz",
        "nic_2025_hierarchy_index.npz",
        "nic_2025_index.meta.json",
    ):
        src = model / name
        if not src.is_file():
            pytest.skip(f"bundled NIC file missing: {name}")
        shutil.copy2(src, copied / name)
        if name.endswith(".npz"):
            with np.load(copied / name, allow_pickle=True) as data:
                before[name] = {
                    key: np.array(data[key], copy=True)
                    for key in data.files
                    if key != "meta_json"
                }

    _pin_bundled_embedding_env(model)
    data_dir = Path(__file__).resolve().parents[1] / "data"
    bundle.restamp_nic_index_metadata(copied, data_dir)

    for standard_key, csv_name in (
        ("nic_2008", "nic_2008_concordance.csv"),
        ("nic_2025", "nic_2025_concordance.csv"),
    ):
        from app.services.standards.classification_standards import (
            _row_dicts_from_tuples,
            parse_concordance_csv,
        )

        matching.set_active_config_key(standard_key)
        rows = _row_dicts_from_tuples(parse_concordance_csv((data_dir / csv_name).read_bytes()))
        fingerprint = pipe._nic_vector_fingerprint(rows)
        sidecar = json.loads((copied / f"{standard_key}_index.meta.json").read_text(encoding="utf-8"))
        assert sidecar["fingerprint"] == fingerprint
        for name in (f"{standard_key}_index.npz", f"{standard_key}_hierarchy_index.npz"):
            with np.load(copied / name, allow_pickle=True) as data:
                meta = json.loads(str(data["meta_json"].item()))
                assert meta["fingerprint"] == fingerprint
                for key, original in before[name].items():
                    assert np.array_equal(data[key], original)
