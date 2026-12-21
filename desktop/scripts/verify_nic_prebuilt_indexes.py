#!/usr/bin/env python3
"""Fail if the packaged runtime rejects a bundled NIC prebuilt index."""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path


SCRIPT_DIR = Path(__file__).resolve().parent
PIN_PATH = SCRIPT_DIR / "embeddinggemma-300m-pin.json"

NIC_STANDARDS = (
    ("nic_2008", "nic_2008_concordance.csv"),
    ("nic_2025", "nic_2025_concordance.csv"),
)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime", type=Path, required=True, help="win-x64 runtime root")
    args = parser.parse_args()
    runtime = args.runtime.resolve()
    backend = runtime / "backend"
    model_dir = runtime / "models" / "embeddinggemma-300m"
    data_dir = backend / "data"
    if str(backend) not in sys.path:
        sys.path.insert(0, str(backend))

    pin = json.loads(PIN_PATH.read_text(encoding="utf-8"))
    os.environ["CUDA_VISIBLE_DEVICES"] = ""
    os.environ["NCO_EMBEDDING_MODEL"] = str(model_dir)
    os.environ["NCO_EMBEDDING_FAMILY"] = str(pin.get("family") or "embeddinggemma")
    os.environ["NCO_EMBEDDING_REVISION"] = str(pin.get("revision") or "")

    from app.services.classification.nco_embedder import (
        load_prebuilt_hierarchy_embeddings,
        load_prebuilt_occupation_embeddings,
    )
    from app.services.classification.nco_matching import set_active_config_key
    from app.services.classification.nco_pipeline import _hierarchy_docs, _nic_vector_fingerprint
    from app.services.standards.classification_standards import (
        _row_dicts_from_tuples,
        parse_concordance_csv,
    )

    for standard_key, csv_name in NIC_STANDARDS:
        csv_path = data_dir / csv_name
        if not csv_path.is_file():
            csv_path = Path(__file__).resolve().parents[2] / "backend" / "data" / csv_name
        if not csv_path.is_file():
            raise SystemExit(f"Catalogue CSV missing for {standard_key}: {csv_name}")
        set_active_config_key(standard_key)
        rows = _row_dicts_from_tuples(parse_concordance_csv(csv_path.read_bytes()))
        fingerprint = _nic_vector_fingerprint(rows)
        codes = [str(row.get("nco_code") or "") for row in rows if row.get("nco_code") and row.get("occupation_title")]
        keys = [f"{doc.get('level')}:{doc.get('code')}" for doc in _hierarchy_docs(rows)]
        leaf = load_prebuilt_occupation_embeddings(
            codes, fingerprint=fingerprint, standard_key=standard_key
        )
        hier = load_prebuilt_hierarchy_embeddings(
            keys, fingerprint=fingerprint, standard_key=standard_key
        )
        if leaf is None or hier is None:
            raise SystemExit(
                f"Packaged runtime rejected {standard_key} prebuilt indexes"
            )
        print(f"accepted {standard_key}: leaf {getattr(leaf, 'shape', '?')} hierarchy {getattr(hier, 'shape', '?')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
