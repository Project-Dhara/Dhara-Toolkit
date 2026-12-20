#!/usr/bin/env python3
"""Build NIC 2008/2025 prebuilt indexes with the runtime Suggest path.

Rows come from ``parse_concordance_csv`` + ``_row_dicts_from_tuples``.
Vectors come from ``load_embedder`` + ``build_index``. NCO indexes are not rebuilt.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
REPO_ROOT = SCRIPT_DIR.parent.parent
BACKEND_ROOT = REPO_ROOT / "backend"
PIN_PATH = SCRIPT_DIR / "embeddinggemma-300m-pin.json"

NIC_STANDARDS = (
    ("nic_2008", "nic_2008_concordance.csv"),
    ("nic_2025", "nic_2025_concordance.csv"),
)


def _prepare_env(model_dir: Path, pin: dict) -> None:
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    os.environ["HF_DATASETS_OFFLINE"] = "1"
    os.environ["NCO_EMBEDDING_MODEL"] = str(model_dir)
    os.environ["NCO_EMBEDDING_FAMILY"] = str(pin.get("family") or "embeddinggemma")
    os.environ["NCO_EMBEDDING_REVISION"] = str(pin.get("revision") or "")
    os.environ["DHARA_PERSIST_EMBEDDING_INDEX"] = "1"
    os.environ["DHARA_EMBEDDING_INDEX_DIR"] = str(model_dir)
    os.environ.setdefault("NCO_EMBEDDING_IDLE_SEC", "0")
    os.environ.setdefault("NCO_EMBEDDING_MIN_RAM_MB", "1")


def build_nic_indexes(model_dir: Path, data_dir: Path) -> None:
    if str(BACKEND_ROOT) not in sys.path:
        sys.path.insert(0, str(BACKEND_ROOT))

    from app.services.classification.nco_embedder import load_embedder
    from app.services.classification.nco_matching import set_active_config_key
    from app.services.classification.nco_pipeline import build_index, clear_index_cache
    from app.services.standards.classification_standards import (
        _row_dicts_from_tuples,
        parse_concordance_csv,
    )

    model = load_embedder()
    if model is None:
        raise SystemExit("Embedding model failed to load for NIC index generation")

    for standard_key, csv_name in NIC_STANDARDS:
        csv_path = data_dir / csv_name
        if not csv_path.is_file():
            raise SystemExit(f"NIC CSV missing: {csv_path}")
        set_active_config_key(standard_key)
        rows = _row_dicts_from_tuples(parse_concordance_csv(csv_path.read_bytes()))
        if not rows:
            raise SystemExit(f"No usable rows in {csv_path}")
        clear_index_cache()
        for name in (
            f"{standard_key}_index.npz",
            f"{standard_key}_hierarchy_index.npz",
        ):
            path = model_dir / name
            if path.is_file():
                path.unlink()
        index = build_index(rows)
        leaf = index.get("embeddings")
        hier = (index.get("hierarchy") or {}).get("embeddings")
        if leaf is None or hier is None:
            raise SystemExit(f"{standard_key}: build_index did not produce embeddings")
        leaf_path = model_dir / f"{standard_key}_index.npz"
        hier_path = model_dir / f"{standard_key}_hierarchy_index.npz"
        meta_path = model_dir / f"{standard_key}_index.meta.json"
        if not leaf_path.is_file() or not hier_path.is_file() or not meta_path.is_file():
            raise SystemExit(f"{standard_key}: persisted NIC index files are missing")
        print(
            f"wrote {leaf_path.name} {getattr(leaf, 'shape', '?')} and "
            f"{hier_path.name} {getattr(hier, 'shape', '?')}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, required=True, help="Bundled model directory")
    parser.add_argument(
        "--data",
        type=Path,
        default=BACKEND_ROOT / "data",
        help="Directory with NIC concordance CSVs",
    )
    args = parser.parse_args()
    pin = json.loads(PIN_PATH.read_text(encoding="utf-8"))
    model_dir = args.model.resolve()
    if not model_dir.is_dir():
        raise SystemExit(f"Model directory missing: {model_dir}")
    _prepare_env(model_dir, pin)
    build_nic_indexes(model_dir, args.data.resolve())
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
