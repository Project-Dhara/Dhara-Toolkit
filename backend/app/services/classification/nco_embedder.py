"""Local NCO embedding model lifecycle (desktop BGE + Docker EmbeddingGemma)."""

from __future__ import annotations

import logging
import os
import threading
import time
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger(__name__)

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

_EMBEDDER = None
_EMBEDDER_TRIED = False
_EMBEDDER_LAST_USED = 0.0
# RLock: get_index holds this while calling load_embedder.
_EMBEDDER_LOCK = threading.RLock()


def embedder_index_lock() -> threading.RLock:
    """Process-wide lock for load_embedder + get_index / index build."""
    return _EMBEDDER_LOCK
_LAST_MODE = "keyword-only"  # semantic | keyword-only
_LAST_REASON = ""
_IDLE_TIMER: Optional[threading.Timer] = None

# Need this much free RAM before loading (MB).
_MIN_RAM_MB = int(os.environ.get("NCO_EMBEDDING_MIN_RAM_MB") or "900")


def _idle_sec() -> float:
    """Seconds of idle before unload. ``0`` = never unload. Default 480."""
    try:
        return float(os.environ.get("NCO_EMBEDDING_IDLE_SEC") or "480")
    except (TypeError, ValueError):
        return 480.0


def embedding_family() -> str:
    explicit = (os.environ.get("NCO_EMBEDDING_FAMILY") or "").strip().lower()
    if explicit:
        return explicit
    name = (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip().lower()
    if "bge" in name:
        return "bge"
    if "embeddinggemma" in name or "gemma" in name:
        return "embeddinggemma"
    return ""


# Bump when leaf/hierarchy search_text, normalize_embeddings, or query
# preprocessing changes. Golden tests lock those strings to this version.
INDEX_PREPROCESS_VERSION = "1"


def resolved_embedding_model_id() -> str:
    """Stable model identity. Local folders use the directory name, not the install path."""
    raw = (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip()
    if not raw:
        return ""
    try:
        path = Path(raw)
        if path.is_dir():
            return path.name
    except OSError:
        pass
    return raw


def runtime_library_versions() -> dict[str, str]:
    versions = {"sentence_transformers": "", "torch": ""}
    try:
        import sentence_transformers

        versions["sentence_transformers"] = str(getattr(sentence_transformers, "__version__", "") or "")
    except Exception:
        pass
    try:
        import torch

        versions["torch"] = str(getattr(torch, "__version__", "") or "")
    except Exception:
        pass
    return versions


def _local_model_dir() -> Optional[Path]:
    raw = (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip()
    if not raw:
        return None
    path = Path(raw)
    try:
        if path.is_dir():
            return path
    except OSError:
        return None
    return None


def effective_max_seq_length() -> Optional[int]:
    """Configured sequence length. Independent of whether the model is in RAM."""
    model_dir = _local_model_dir()
    if model_dir is not None:
        cfg = model_dir / "sentence_bert_config.json"
        if cfg.is_file():
            try:
                import json

                data = json.loads(cfg.read_text(encoding="utf-8"))
                value = data.get("max_seq_length")
                if value is not None:
                    return int(value)
            except Exception:
                pass
    if _EMBEDDER is not None:
        value = getattr(_EMBEDDER, "max_seq_length", None)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def embedding_dtype_name() -> str:
    try:
        import torch

        return "float16" if torch.cuda.is_available() else "float32"
    except Exception:
        return "float32"


def embedding_truncate_dim() -> Optional[int]:
    raw = (os.environ.get("NCO_EMBEDDING_TRUNCATE_DIM") or "").strip()
    if raw:
        try:
            return int(raw)
        except ValueError:
            return None
    if _EMBEDDER is not None:
        value = getattr(_EMBEDDER, "truncate_dim", None)
        if value is not None:
            try:
                return int(value)
            except (TypeError, ValueError):
                return None
    return None


def embedding_config_fingerprint() -> dict[str, Any]:
    max_seq = effective_max_seq_length()
    return {
        "model": resolved_embedding_model_id(),
        "revision": (os.environ.get("NCO_EMBEDDING_REVISION") or "").strip(),
        "family": embedding_family(),
        "max_seq_length": max_seq,
        "truncation": max_seq is not None,
        "dtype": embedding_dtype_name(),
        "truncate_dim": embedding_truncate_dim(),
        "preprocess_version": INDEX_PREPROCESS_VERSION,
        "normalize_embeddings": True,
        "query_preprocess": "bge_prefix" if embedding_family() == "bge" else "identity",
    }


def nic_standard_key(standard_key: Optional[str] = None) -> bool:
    key = (standard_key or _active_standard_key()).strip().lower()
    return key.startswith("nic_")


def nic_prebuilt_metadata(
    *,
    standard_key: str,
    fingerprint: str,
    dim: int,
    count: int,
) -> dict[str, Any]:
    versions = runtime_library_versions()
    identity = embedding_config_fingerprint()
    return {
        "standard_key": standard_key,
        "model": identity["model"],
        "revision": identity["revision"],
        "family": identity["family"],
        "max_seq_length": identity["max_seq_length"],
        "truncation": identity["truncation"],
        "dtype": identity["dtype"],
        "truncate_dim": identity["truncate_dim"],
        "preprocess_version": identity["preprocess_version"],
        "fingerprint": fingerprint,
        "sentence_transformers": versions["sentence_transformers"],
        "torch": versions["torch"],
        "dim": dim,
        "count": count,
    }


def nic_prebuilt_meta_ok(
    meta: Optional[dict],
    *,
    standard_key: str,
    fingerprint: Optional[str],
) -> bool:
    """NIC-only acceptance. Existing NCO files do not use this check."""
    if not nic_standard_key(standard_key):
        return True
    if not isinstance(meta, dict):
        logger.warning("NIC prebuilt index missing metadata — ignoring")
        return False
    if str(meta.get("standard_key") or "").strip().lower() != standard_key.strip().lower():
        logger.warning("NIC prebuilt standard_key mismatch — ignoring")
        return False
    if not fingerprint or str(meta.get("fingerprint") or "") != str(fingerprint):
        logger.warning("NIC prebuilt fingerprint mismatch — ignoring")
        return False
    versions = runtime_library_versions()
    if str(meta.get("sentence_transformers") or "") != versions["sentence_transformers"]:
        logger.warning("NIC prebuilt sentence-transformers version mismatch — ignoring")
        return False
    if str(meta.get("torch") or "") != versions["torch"]:
        logger.warning("NIC prebuilt torch version mismatch — ignoring")
        return False
    identity = embedding_config_fingerprint()
    for field in (
        "model",
        "revision",
        "family",
        "preprocess_version",
        "dtype",
    ):
        if str(meta.get(field) or "") != str(identity.get(field) or ""):
            logger.warning("NIC prebuilt %s mismatch — ignoring", field)
            return False
    if meta.get("max_seq_length") != identity.get("max_seq_length"):
        logger.warning("NIC prebuilt max_seq_length mismatch — ignoring")
        return False
    if bool(meta.get("truncation")) != bool(identity.get("truncation")):
        logger.warning("NIC prebuilt truncation mismatch — ignoring")
        return False
    if meta.get("truncate_dim") != identity.get("truncate_dim"):
        logger.warning("NIC prebuilt truncate_dim mismatch — ignoring")
        return False
    return True


def query_text_for_encode(text: str) -> str:
    """Apply model-specific retrieval instruction to queries only (not passages)."""
    raw = str(text or "")
    if embedding_family() == "bge":
        if raw.startswith(BGE_QUERY_PREFIX):
            return raw
        return BGE_QUERY_PREFIX + raw
    return raw


def retrieval_status() -> dict[str, str]:
    return {"retrieval_mode": _LAST_MODE, "retrieval_reason": _LAST_REASON}


def set_retrieval_status(mode: str, reason: str = "") -> None:
    global _LAST_MODE, _LAST_REASON
    _LAST_MODE = mode
    _LAST_REASON = reason or ""


def clear_embedder() -> None:
    global _EMBEDDER, _EMBEDDER_TRIED, _EMBEDDER_LAST_USED, _IDLE_TIMER
    with _EMBEDDER_LOCK:
        if _IDLE_TIMER is not None:
            try:
                _IDLE_TIMER.cancel()
            except Exception:
                pass
            _IDLE_TIMER = None
        _EMBEDDER = None
        _EMBEDDER_TRIED = False
        _EMBEDDER_LAST_USED = 0.0


def _schedule_idle_unload() -> None:
    global _IDLE_TIMER
    idle_sec = _idle_sec()
    if idle_sec <= 0:
        return

    def _fire() -> None:
        global _EMBEDDER, _EMBEDDER_LAST_USED, _EMBEDDER_TRIED
        from app.services.classification.nco_match_lock import MATCH_LOCK, match_in_progress

        # Lock order: MATCH_LOCK first, then _EMBEDDER_LOCK. Never reverse.
        with MATCH_LOCK:
            with _EMBEDDER_LOCK:
                if match_in_progress():
                    _schedule_idle_unload()
                    return
                idle_for = time.monotonic() - _EMBEDDER_LAST_USED
                if idle_for < (idle_sec - 1.0):
                    return
                if _EMBEDDER is not None:
                    logger.info("Unloading NCO embedding model after %.0fs idle", idle_for)
                    _EMBEDDER = None
                    # Allow a later request to try again.
                    _EMBEDDER_TRIED = False

    # Timer bookkeeping stays on _EMBEDDER_LOCK only. The fire callback takes
    # MATCH_LOCK first so idle unload cannot invert the lock order.
    with _EMBEDDER_LOCK:
        if _IDLE_TIMER is not None:
            try:
                _IDLE_TIMER.cancel()
            except Exception:
                pass
        _IDLE_TIMER = threading.Timer(idle_sec, _fire)
        _IDLE_TIMER.daemon = True
        _IDLE_TIMER.start()


def _available_ram_mb() -> Optional[int]:
    try:
        from app.services.llm_prompts import _available_ram_mb as _ram

        return _ram()
    except Exception:
        return None


def _ram_ok() -> tuple[bool, str]:
    avail = _available_ram_mb()
    if avail is None:
        return True, ""
    if avail < _MIN_RAM_MB:
        return False, f"only {avail} MB RAM available (need {_MIN_RAM_MB} MB for embeddings)"
    return True, ""


def _gemma_terms_accepted() -> tuple[bool, str]:
    """True when acceptance file hash matches DHARA_GEMMA_TERMS_EXPECTED_HASH.

    Empty expected hash → no gate (non-desktop / SkipEmbeddings builds).
    """
    expected = (os.environ.get("DHARA_GEMMA_TERMS_EXPECTED_HASH") or "").strip().lower()
    if not expected:
        return True, ""
    path = (os.environ.get("DHARA_GEMMA_TERMS_ACCEPTANCE_FILE") or "").strip()
    if not path:
        return False, "Gemma terms not accepted"
    try:
        import json
        from pathlib import Path

        raw = Path(path).read_text(encoding="utf-8")
        data = json.loads(raw)
        got = str(data.get("hash") or "").strip().lower()
        accepted_at = data.get("acceptedAt")
        declined_at = data.get("declinedAt")
        if declined_at and not accepted_at:
            return False, "Gemma terms not accepted"
        if got == expected and accepted_at:
            return True, ""
    except Exception:
        pass
    return False, "Gemma terms not accepted"


def touch_embedder_used() -> None:
    global _EMBEDDER_LAST_USED
    _EMBEDDER_LAST_USED = time.monotonic()
    _schedule_idle_unload()


def load_embedder() -> Any:
    """Lazy-load SentenceTransformer from NCO_EMBEDDING_MODEL (path or Hub id)."""
    global _EMBEDDER, _EMBEDDER_TRIED, _EMBEDDER_LAST_USED

    with _EMBEDDER_LOCK:
        if _EMBEDDER is not None:
            return _EMBEDDER
        if _EMBEDDER_TRIED:
            return None
        _EMBEDDER_TRIED = True

    name = (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip()
    if not name:
        set_retrieval_status("keyword-only", "NCO_EMBEDDING_MODEL unset")
        return None

    # Desktop EmbeddingGemma: require Gemma terms acceptance (hash match).
    # NCO_EMBEDDING_MODEL stays set; decline / missing accept → keyword-only.
    # Do not stick _EMBEDDER_TRIED — accept in-app must work on next encode
    # without restarting the worker.
    terms_ok, terms_reason = _gemma_terms_accepted()
    if not terms_ok:
        logger.warning("Skipping NCO embedder load: %s", terms_reason)
        set_retrieval_status("keyword-only", terms_reason)
        with _EMBEDDER_LOCK:
            _EMBEDDER_TRIED = False
        return None

    ok, reason = _ram_ok()
    if not ok:
        logger.warning("Skipping NCO embedder load: %s", reason)
        set_retrieval_status("keyword-only", reason)
        with _EMBEDDER_LOCK:
            _EMBEDDER_TRIED = False  # retry when RAM recovers
        return None

    try:
        import torch
        from sentence_transformers import SentenceTransformer

        path = Path(name)
        local_only = path.is_dir()
        # Desktop enforces offline Hub; Hub ids (Docker) may still download.
        offline = (os.environ.get("HF_HUB_OFFLINE") or "").strip() in ("1", "true", "yes")
        token = os.environ.get("HF_TOKEN") or os.environ.get("HUGGING_FACE_HUB_TOKEN") or None
        dtype = torch.float16 if torch.cuda.is_available() else torch.float32
        kwargs = {
            "trust_remote_code": True,
            "model_kwargs": {
                "torch_dtype": dtype,
                "low_cpu_mem_usage": True,
            },
        }
        if local_only or offline:
            kwargs["local_files_only"] = True
        if token and not local_only and not offline:
            kwargs["token"] = token

        model = SentenceTransformer(name, **kwargs)
        if not torch.cuda.is_available():
            model = model.to("cpu")

        with _EMBEDDER_LOCK:
            _EMBEDDER = model
            _EMBEDDER_LAST_USED = time.monotonic()
        set_retrieval_status("semantic", "")
        _schedule_idle_unload()
        logger.info("Loaded NCO embedding model from %s", name)
        return model
    except Exception as e:
        logger.warning("Failed to load NCO embedding model (%s): %s", name, e)
        set_retrieval_status("keyword-only", str(e).strip() or e.__class__.__name__)
        with _EMBEDDER_LOCK:
            _EMBEDDER = None
        return None


def _active_standard_key() -> str:
    try:
        from app.services.classification.nco_matching import get_active_config

        raw = str(getattr(get_active_config(), "id", "") or "").strip()
    except Exception:
        raw = ""
    return (raw or "unknown").lower()


def embedding_index_dir() -> Path:
    """Directory for per-standard ``{id}_index.npz`` / hierarchy files."""
    explicit = (os.environ.get("DHARA_EMBEDDING_INDEX_DIR") or "").strip()
    if explicit:
        return Path(explicit)
    root = (os.environ.get("DHARA_DATA_DIR") or "").strip() or str(Path.cwd() / "data")
    return Path(root) / "embedding_indexes"


def _persist_embedding_index_enabled() -> bool:
    return (os.environ.get("DHARA_PERSIST_EMBEDDING_INDEX") or "").strip().lower() in (
        "1",
        "true",
        "yes",
        "on",
    )


def _legacy_model_index_dirs() -> list[Path]:
    dirs: list[Path] = []
    name = (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip()
    if name:
        path = Path(name)
        if path.is_dir():
            dirs.append(path)
    backend_dir = (os.environ.get("DHARA_BACKEND_DIR") or "").strip()
    if backend_dir:
        dirs.append(
            Path(backend_dir).parent / "models" / "embeddinggemma-300m"
        )
    return dirs


def prebuilt_index_path(standard_key: Optional[str] = None) -> Optional[Path]:
    """Resolve occupation embedding npz for the active (or given) standard.

    Prefers ``DHARA_DATA_DIR/embedding_indexes/{standard}_index.npz``, then
    legacy desktop ``nco_index.npz`` next to the local model folder (NCO only).
    """
    key = (standard_key or _active_standard_key()).strip().lower() or "unknown"
    candidates: list[Path] = [
        embedding_index_dir() / f"{key}_index.npz",
    ]
    if key.startswith("nco"):
        candidates.append(embedding_index_dir() / "nco_index.npz")
        for model_dir in _legacy_model_index_dirs():
            candidates.append(model_dir / "nco_index.npz")
            candidates.append(model_dir / f"{key}_index.npz")
    else:
        for model_dir in _legacy_model_index_dirs():
            candidates.append(model_dir / f"{key}_index.npz")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def prebuilt_hierarchy_index_path(standard_key: Optional[str] = None) -> Optional[Path]:
    """Resolve hierarchy embedding npz for the active (or given) standard."""
    key = (standard_key or _active_standard_key()).strip().lower() or "unknown"
    candidates: list[Path] = [
        embedding_index_dir() / f"{key}_hierarchy_index.npz",
    ]
    if key.startswith("nco"):
        candidates.append(embedding_index_dir() / "nco_hierarchy_index.npz")
        for model_dir in _legacy_model_index_dirs():
            candidates.append(model_dir / "nco_hierarchy_index.npz")
            candidates.append(model_dir / f"{key}_hierarchy_index.npz")
    else:
        for model_dir in _legacy_model_index_dirs():
            candidates.append(model_dir / f"{key}_hierarchy_index.npz")
    # Sibling of a resolved occupation index (same directory).
    occ = prebuilt_index_path(key)
    if occ is not None:
        candidates.append(occ.parent / f"{key}_hierarchy_index.npz")
        if key.startswith("nco"):
            candidates.append(occ.parent / "nco_hierarchy_index.npz")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None


def _meta_revision_ok(meta: dict) -> bool:
    pin_rev = (os.environ.get("NCO_EMBEDDING_REVISION") or "").strip()
    if pin_rev and meta.get("revision") and meta["revision"] != pin_rev:
        logger.warning(
            "Prebuilt index revision %s != env %s — ignoring",
            meta.get("revision"),
            pin_rev,
        )
        return False
    return True


def _prebuilt_meta(data) -> Optional[dict]:
    import json

    meta_raw = data.get("meta_json")
    if meta_raw is None:
        return None
    meta = json.loads(str(meta_raw.item() if hasattr(meta_raw, "item") else meta_raw))
    return meta if isinstance(meta, dict) else None


def load_prebuilt_occupation_embeddings(
    doc_codes: list[str],
    *,
    fingerprint: Optional[str] = None,
    standard_key: Optional[str] = None,
):
    """Return float matrix aligned to doc_codes, or None if missing/mismatched."""
    key = (standard_key or _active_standard_key()).strip().lower() or "unknown"
    path = prebuilt_index_path(key)
    if path is None:
        return None
    try:
        import numpy as np

        data = np.load(path, allow_pickle=True)
        codes = [str(c) for c in data["codes"].tolist()]
        embeddings = data["embeddings"]
        meta = _prebuilt_meta(data)
        if meta is not None and not _meta_revision_ok(meta):
            return None
        if nic_standard_key(key) and not nic_prebuilt_meta_ok(
            meta, standard_key=key, fingerprint=fingerprint
        ):
            return None
        if codes != list(doc_codes):
            # Allow reordering by code map when lengths match and sets equal.
            if len(codes) != len(doc_codes) or set(codes) != set(doc_codes):
                logger.warning(
                    "Prebuilt index code list mismatch (%s vs %s docs) at %s — ignoring",
                    len(codes),
                    len(doc_codes),
                    path,
                )
                return None
            index_of = {c: i for i, c in enumerate(codes)}
            order = [index_of[c] for c in doc_codes]
            embeddings = embeddings[order]
        logger.info("Loaded prebuilt occupation embeddings from %s", path)
        return embeddings
    except Exception as e:
        logger.warning("Could not load prebuilt occupation index %s: %s", path, e)
        return None


def load_prebuilt_hierarchy_embeddings(
    keys: list[str],
    *,
    fingerprint: Optional[str] = None,
    standard_key: Optional[str] = None,
):
    """Return float matrix aligned to ``level:code`` keys, or None."""
    key = (standard_key or _active_standard_key()).strip().lower() or "unknown"
    path = prebuilt_hierarchy_index_path(key)
    if path is None:
        return None
    try:
        import numpy as np

        data = np.load(path, allow_pickle=True)
        stored_keys = [str(c) for c in data["keys"].tolist()]
        embeddings = data["embeddings"]
        meta = _prebuilt_meta(data)
        if meta is not None and not _meta_revision_ok(meta):
            return None
        if nic_standard_key(key) and not nic_prebuilt_meta_ok(
            meta, standard_key=key, fingerprint=fingerprint
        ):
            return None
        if stored_keys != list(keys):
            if len(stored_keys) != len(keys) or set(stored_keys) != set(keys):
                logger.warning(
                    "Prebuilt hierarchy index key mismatch (%s vs %s) at %s — ignoring",
                    len(stored_keys),
                    len(keys),
                    path,
                )
                return None
            index_of = {c: i for i, c in enumerate(stored_keys)}
            order = [index_of[c] for c in keys]
            embeddings = embeddings[order]
        logger.info("Loaded prebuilt hierarchy embeddings from %s", path)
        return embeddings
    except Exception as e:
        logger.warning("Could not load prebuilt hierarchy index %s: %s", path, e)
        return None


def persist_prebuilt_occupation_embeddings(
    doc_codes: list[str],
    embeddings: Any,
    *,
    titles: Optional[list[str]] = None,
    standard_key: Optional[str] = None,
    fingerprint: Optional[str] = None,
) -> Optional[Path]:
    """Write occupation catalogue vectors for later cold starts (same vectors as live encode)."""
    if not _persist_embedding_index_enabled() or embeddings is None or not doc_codes:
        return None
    try:
        import json

        import numpy as np

        key = (standard_key or _active_standard_key()).strip().lower() or "unknown"
        out_dir = embedding_index_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{key}_index.npz"
        arr = np.asarray(embeddings, dtype=np.float32)
        dim = int(arr.shape[1]) if arr.ndim == 2 else 0
        if nic_standard_key(key):
            meta = nic_prebuilt_metadata(
                standard_key=key,
                fingerprint=str(fingerprint or ""),
                dim=dim,
                count=len(doc_codes),
            )
        else:
            meta = {
                "standard_key": key,
                "model": (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip(),
                "revision": (os.environ.get("NCO_EMBEDDING_REVISION") or "").strip(),
                "family": embedding_family(),
                "dim": dim,
                "count": len(doc_codes),
            }
        payload = {
            "embeddings": arr,
            "codes": np.asarray(list(doc_codes), dtype=object),
            "meta_json": np.asarray(json.dumps(meta)),
        }
        if titles is not None:
            payload["titles"] = np.asarray(list(titles), dtype=object)
        np.savez_compressed(out, **payload)
        (out_dir / f"{key}_index.meta.json").write_text(
            json.dumps(meta, indent=2), encoding="utf-8"
        )
        logger.info("Persisted prebuilt occupation index %s (%s x %s)", out, arr.shape[0], arr.shape[1] if arr.ndim == 2 else "?")
        return out
    except Exception as e:
        logger.warning("Could not persist occupation embedding index: %s", e)
        return None


def persist_prebuilt_hierarchy_embeddings(
    keys: list[str],
    embeddings: Any,
    *,
    standard_key: Optional[str] = None,
    fingerprint: Optional[str] = None,
) -> Optional[Path]:
    """Write hierarchy node vectors for later cold starts."""
    if not _persist_embedding_index_enabled() or embeddings is None or not keys:
        return None
    try:
        import json

        import numpy as np

        key = (standard_key or _active_standard_key()).strip().lower() or "unknown"
        out_dir = embedding_index_dir()
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{key}_hierarchy_index.npz"
        arr = np.asarray(embeddings, dtype=np.float32)
        dim = int(arr.shape[1]) if arr.ndim == 2 else 0
        if nic_standard_key(key):
            meta = nic_prebuilt_metadata(
                standard_key=key,
                fingerprint=str(fingerprint or ""),
                dim=dim,
                count=len(keys),
            )
            meta["kind"] = "hierarchy"
        else:
            meta = {
                "standard_key": key,
                "model": (os.environ.get("NCO_EMBEDDING_MODEL") or "").strip(),
                "revision": (os.environ.get("NCO_EMBEDDING_REVISION") or "").strip(),
                "family": embedding_family(),
                "dim": dim,
                "count": len(keys),
            }
        np.savez_compressed(
            out,
            embeddings=arr,
            keys=np.asarray(list(keys), dtype=object),
            meta_json=np.asarray(json.dumps(meta)),
        )
        logger.info(
            "Persisted prebuilt hierarchy index %s (%s x %s)",
            out,
            arr.shape[0],
            arr.shape[1] if arr.ndim == 2 else "?",
        )
        return out
    except Exception as e:
        logger.warning("Could not persist hierarchy embedding index: %s", e)
        return None
