#!/usr/bin/env python3
"""Build per-standard prebuilt catalogue embedding indexes (same vectors as Suggest).

Uses the live ``build_index`` encode path, then writes
``$DHARA_DATA_DIR/embedding_indexes/{standard}_index.npz`` (+ hierarchy).

Requires ``NCO_EMBEDDING_MODEL`` (and HF_TOKEN for gated Hub models). Does not
change ranking logic — it only caches what Suggest would encode anyway.

Examples::

    cd backend
    DHARA_PERSIST_EMBEDDING_INDEX=1 DHARA_DATA_DIR=./data \\
      python -m scripts.build_embedding_indexes --standards nic_2025,nco_2015
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--standards",
        default="nco_2015,nic_2008,nic_2025",
        help="Comma-separated config_key values (default: all three)",
    )
    args = parser.parse_args(argv)

    os.environ.setdefault("DHARA_PERSIST_EMBEDDING_INDEX", "1")
    backend_root = Path(__file__).resolve().parents[1]
    if not (os.environ.get("DHARA_DATA_DIR") or "").strip():
        os.environ["DHARA_DATA_DIR"] = str(backend_root / "data")
    if str(backend_root) not in sys.path:
        sys.path.insert(0, str(backend_root))

    from app.db.session import dbapi_connection, session_scope
    from app.services.classification import nco_matching as nm
    from app.services.classification.nco_embedder import (
        embedding_index_dir,
        load_embedder,
    )
    from app.services.classification.nco_matching import get_active_config
    from app.services.classification.nco_pipeline import build_index, clear_index_cache
    from app.services.standards.classification_standards import (
        list_standards,
        load_standard_for_matching,
    )

    wanted = [s.strip() for s in str(args.standards).split(",") if s.strip()]
    if not wanted:
        print("No standards requested", file=sys.stderr)
        return 2

    model = load_embedder()
    if model is None:
        print(
            "Embedding model failed to load — set NCO_EMBEDDING_MODEL / HF_TOKEN",
            file=sys.stderr,
        )
        return 1

    print(f"Index dir: {embedding_index_dir()}")

    with session_scope() as session:
        conn = dbapi_connection(session)
        standards = list_standards(conn)
        by_key: dict[str, int] = {}
        for row in standards:
            cfg = str(row.get("config_key") or "").strip()
            if cfg:
                by_key[cfg] = int(row["id"])

        for key in wanted:
            std_id = by_key.get(key)
            if std_id is None:
                print(f"SKIP {key}: not found in classification_standards", file=sys.stderr)
                continue

            clear_index_cache()
            load_standard_for_matching(conn, std_id)
            active = str(getattr(get_active_config(), "id", "") or "")
            print(f"Building index for {active} (db id={std_id})…")

            out_dir = embedding_index_dir()
            out_dir.mkdir(parents=True, exist_ok=True)
            for name in (f"{active}_index.npz", f"{active}_hierarchy_index.npz"):
                p = out_dir / name
                if p.is_file():
                    p.unlink()

            leaf_rows = nm._load_all_codes(conn)  # noqa: SLF001
            index = build_index(leaf_rows)
            occ = index.get("embeddings")
            hier = (index.get("hierarchy") or {}).get("embeddings")
            print(
                "  occupation embeddings: "
                f"{None if occ is None else getattr(occ, 'shape', type(occ))}"
            )
            print(
                "  hierarchy embeddings: "
                f"{None if hier is None else getattr(hier, 'shape', type(hier))}"
            )

    print("Done.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
