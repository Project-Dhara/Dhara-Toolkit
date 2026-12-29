#!/usr/bin/env python3
"""Build one state's LGD file from exports downloaded from the LGD portal.

The LGD portal has no API, so each state is downloaded by hand. Pass the
village-wise CSV, the folder of Excel exports the portal's download gives, or
both::

    python scripts/build_lgd_state.py LGD_Goa_villages_08Dec2026.csv \\
        ~/Downloads/downloadDir2026_12_29_13_36_09_879/

Used: villages (required; CSV and/or Excel, cross-checked), districts and
sub-districts (census codes, local names), urban local bodies and their
wards, and the village-to-gram-panchayat mapping. Other exports are listed
as skipped, with the reason.

This copies the used exports into ``data/lgd/sources/<code>_<state>/`` and
writes ``data/lgd/states/<code>_<state>.json``. Commit both. Then run the LGD
tests: ``tests/unit/classification/lgd/test_golden_matches.py`` shows any
change in how existing labels match; review it and regenerate with
``LGD_GOLDEN_UPDATE=1`` if the change is expected.

Options:
  --check   validate and print the report; write nothing
  --force   replace an existing state file and its sources
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "lgd"
sys.path.insert(0, str(ROOT))

from app.services.classification.lgd_exports import (  # noqa: E402
    build_state_from_exports,
    describe,
    export_summary,
    read_export,
    source_file_name,
)
from app.services.classification.lgd_state_files import (  # noqa: E402
    LgdBuildError,
    state_file_name,
)

_EXTENSIONS = {".csv", ".xls", ".xml"}


def load_index_state(code: str) -> dict | None:
    index = DATA / "states_index.json"
    if not index.is_file():
        return None
    for state in json.loads(index.read_text(encoding="utf-8")).get("revenue") or []:
        if str(state.get("state_lgd_code")) == code:
            return state
    return None


def build(paths: list[Path]):
    """(data, notes, exports) from export files. Raises LgdBuildError."""
    exports = [read_export(p.name, p.read_bytes()) for p in paths]
    probe, _ = build_state_from_exports(exports)
    code = probe["state_lgd_code"]
    data, notes = build_state_from_exports(exports, index_state=load_index_state(code))
    folder = state_file_name(code, data["state_name_english"])[:-5]
    data["source"] = f"sources/{folder}"
    data["sources"] = export_summary(exports)
    return data, notes, exports


def _files(paths: list[Path]) -> list[Path]:
    out: list[Path] = []
    for path in paths:
        if path.is_dir():
            out.extend(sorted(p for p in path.iterdir() if p.suffix.lower() in _EXTENSIONS))
        elif path.is_file():
            out.append(path)
        else:
            raise LgdBuildError(f"{path} not found")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("inputs", type=Path, nargs="+", help="export files and/or folders")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    try:
        paths = _files(args.inputs)
        data, notes, exports = build(paths)
    except LgdBuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    code, name = data["state_lgd_code"], data["state_name_english"]
    if load_index_state(code) is None:
        print(f"warning: state code {code} ({name}) is not in states_index.json")
    out = DATA / "states" / state_file_name(code, name)
    sources = DATA / data["source"]
    print(f"{name} (LGD {code}), downloaded {data['downloaded'] or 'unknown'}")
    print("\n".join(describe(exports)))
    print("  counts: " + ", ".join(f"{k} {v}" for k, v in data["validation"]["counts"].items()))
    for note in data["validation"]["issues"] + notes:
        print(f"  note: {note}")
    if args.check:
        print(f"  --check: would write {out.relative_to(ROOT)}")
        return 0
    if out.exists() and not args.force:
        print(f"error: {out.relative_to(ROOT)} exists; pass --force to replace it", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    if sources.exists() and args.force:
        shutil.rmtree(sources)
    sources.mkdir(parents=True, exist_ok=True)
    # Write from the bytes already read: an input may sit in the folder just cleared.
    for export in exports:
        if export.used:
            (sources / source_file_name(export)).write_bytes(export.raw)
    print(f"  wrote {out.relative_to(ROOT)}")
    print(f"  kept {sum(e.used for e in exports)} source file(s) in {sources.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
