"""Docker async Suggest job gates. Does not change matching scores."""
from __future__ import annotations

from pathlib import Path
from unittest.mock import MagicMock, patch

import numpy as np

from app.services.classification import nco_embedder as emb
from app.services.classification import nco_match_jobs as jobs


ROOT = Path(__file__).resolve().parents[2]


def test_compose_backend_and_worker_share_cache_mounts():
    text = (ROOT / "docker-compose.yml").read_text(encoding="utf-8")
    assert 'DHARA_NCO_ASYNC_JOBS: "1"' in text
    assert 'DHARA_NCO_REQUIRE_SEMANTIC: "1"' in text
    assert 'DHARA_PERSIST_EMBEDDING_INDEX: "1"' in text
    assert text.count("HF_HOME: /backend/data/hf_cache") >= 2
    assert text.count("DHARA_DATA_DIR: /backend/data") >= 2
    assert text.count("- ./backend:/backend") >= 2
    desktop = (ROOT / "desktop" / "src" / "main" / "backend-env.ts").read_text(
        encoding="utf-8"
    )
    assert "DHARA_NCO_ASYNC_JOBS" not in desktop
    assert "DHARA_NCO_REQUIRE_SEMANTIC" not in desktop


def test_finalize_semantic_result_stays_done(monkeypatch):
    monkeypatch.setenv("DHARA_NCO_REQUIRE_SEMANTIC", "1")
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "google/embeddinggemma-300m")
    result = {
        "matches": {"Teacher": {"code": "2310"}},
        "retrieval_mode": "semantic",
        "retrieval_reason": "",
    }
    status, stored, error = jobs.finalize_nco_match_result(result)
    assert status == "done"
    assert stored is result
    assert error is None


def test_finalize_keyword_only_is_error_and_keeps_metadata(monkeypatch):
    monkeypatch.setenv("DHARA_NCO_REQUIRE_SEMANTIC", "1")
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "google/embeddinggemma-300m")
    result = {
        "matches": {"Teacher": {"code": "2310"}},
        "retrieval_mode": "keyword-only",
        "retrieval_reason": "Failed to load NCO embedding model",
    }
    status, stored, error = jobs.finalize_nco_match_result(result)
    assert status == "error"
    assert stored == result
    assert stored["retrieval_mode"] == "keyword-only"
    assert stored["retrieval_reason"] == "Failed to load NCO embedding model"
    assert error == jobs.SEMANTIC_UNAVAILABLE_ERROR
    pub = jobs.job_public(
        {
            "id": "11111111-1111-1111-1111-111111111111",
            "status": "error",
            "stage": "error",
            "fingerprint": "abc",
            "error": error,
            "result": stored,
        }
    )
    assert "matches" not in pub
    assert pub["error"] == jobs.SEMANTIC_UNAVAILABLE_ERROR


def test_finalize_desktop_keyword_only_still_done(monkeypatch):
    monkeypatch.delenv("DHARA_NCO_REQUIRE_SEMANTIC", raising=False)
    monkeypatch.setenv("NCO_EMBEDDING_MODEL", "google/embeddinggemma-300m")
    result = {"matches": {}, "retrieval_mode": "keyword-only"}
    status, stored, error = jobs.finalize_nco_match_result(result)
    assert status == "done"
    assert stored is result
    assert error is None


def test_run_payload_loads_requested_standard_id(monkeypatch):
    seen = {}

    def _load(conn, standard_id):
        seen["standard_id"] = standard_id
        return 1

    monkeypatch.setattr(
        "app.services.classification.nco_embedder.load_embedder",
        lambda: object(),
    )
    monkeypatch.setattr(
        "app.services.classification.nco_embedder.retrieval_status",
        lambda: {"retrieval_mode": "semantic", "retrieval_reason": ""},
    )
    session = MagicMock()
    scope = MagicMock()
    scope.__enter__.return_value = session
    scope.__exit__.return_value = None
    with patch("app.db.session.session_scope", return_value=scope), patch(
        "app.db.session.dbapi_connection", return_value=MagicMock()
    ), patch(
        "app.services.standards.classification_standards.load_standard_for_matching",
        side_effect=_load,
    ), patch(
        "app.services.classification.nco_matching.match_occupations",
        return_value={"Teacher": {"code": "2310"}},
    ):
        result, _timings = jobs.run_nco_match_payload(
            {
                "id": "job-1",
                "request": {
                    "values": ["Teacher"],
                    "standard_id": 12,
                    "llm": {},
                },
            }
        )
    assert seen["standard_id"] == 12
    assert result["matches"]["Teacher"]["code"] == "2310"
    assert result["retrieval_mode"] == "semantic"


def test_persisted_index_fingerprint_match_loads_vectors(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nco_2015")
    vectors = np.asarray([[0.1, 0.2], [0.3, 0.4]], dtype=np.float32)
    path = emb.persist_prebuilt_occupation_embeddings(
        ["1111", "2222"],
        vectors,
        standard_key="nco_2015",
        fingerprint="fp-nco",
    )
    assert path is not None
    loaded = emb.load_prebuilt_occupation_embeddings(
        ["1111", "2222"],
        fingerprint="fp-nco",
        standard_key="nco_2015",
    )
    assert loaded is not None
    assert np.allclose(loaded, vectors)


def test_persisted_index_fingerprint_mismatch_falls_back(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(emb, "_active_standard_key", lambda: "nic_2008")
    path = emb.persist_prebuilt_occupation_embeddings(
        ["01111"],
        np.asarray([[0.1, 0.2]], dtype=np.float32),
        standard_key="nic_2008",
        fingerprint="fp-old",
    )
    assert path is not None
    loaded = emb.load_prebuilt_occupation_embeddings(
        ["01111"],
        fingerprint="fp-old",
        standard_key="nic_2008",
    )
    assert loaded is not None
    assert (
        emb.load_prebuilt_occupation_embeddings(
            ["01111"],
            fingerprint="fp-new",
            standard_key="nic_2008",
        )
        is None
    )


def test_stale_worker_status_is_not_fresh(tmp_path, monkeypatch):
    monkeypatch.setenv("DHARA_DATA_DIR", str(tmp_path))
    jobs.write_worker_status("idle")
    status = jobs.read_worker_status(max_age_sec=0)
    assert status["fresh"] is False
