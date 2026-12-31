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

This writes ``data/lgd/states/<code>_<state>.json.gz`` (compact, gzipped
JSON). The exports themselves are not kept: they are read once, and the state
file records each one used (file name, kind, download date, row count and
SHA-256) under ``sources``, so a later rebuild can be checked against the
same downloads. Commit the state file. Then run the LGD
tests: ``tests/unit/classification/lgd/test_golden_matches.py`` shows any
change in how existing labels match; review it and regenerate with
``LGD_GOLDEN_UPDATE=1`` if the change is expected.

Options:
  --check   validate and print the report; write nothing
  --force   replace an existing state file
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "lgd"
sys.path.insert(0, str(ROOT))

from app.services.classification.lgd_exports import (  # noqa: E402
    build_state_from_exports,
    describe,
    export_manifest,
    read_export,
)
from app.services.classification.lgd_state_files import (  # noqa: E402
    LgdBuildError,
    state_file_name,
    write_state_file,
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
    # The Excel exports name their state in the title; a CSV alone does not,
    # so then build once to learn it (cheap for the one-file case).
    codes = {e.state[0] for e in exports if e.used and e.state}
    if len(codes) == 1:
        code = codes.pop()
    else:
        code = build_state_from_exports(exports)[0]["state_lgd_code"]
    data, notes = build_state_from_exports(exports, index_state=load_index_state(code))
    data["source"] = "LGD portal exports (see sources)"
    data["sources"] = export_manifest(exports)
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
    # The same state stored the older way (plain .json) is replaced too.
    stale = [p for p in (out.with_suffix(""),) if p.exists()]
    print(f"{name} (LGD {code}), downloaded {data['downloaded'] or 'unknown'}")
    print("\n".join(describe(exports)))
    print("  counts: " + ", ".join(f"{k} {v}" for k, v in data["validation"]["counts"].items()))
    for note in data["validation"]["issues"] + notes:
        print(f"  note: {note}")
    if args.check:
        print(f"  --check: would write {out.relative_to(ROOT)}")
        return 0
    existing = [p for p in [out, *stale] if p.exists()]
    if existing and not args.force:
        print(f"error: {existing[0].relative_to(ROOT)} exists; pass --force to replace it", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    write_state_file(out, data)
    for path in stale:
        path.unlink()
        print(f"  removed {path.relative_to(ROOT)}")
    print(f"  wrote {out.relative_to(ROOT)} ({out.stat().st_size / 1e3:,.0f} kB)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
