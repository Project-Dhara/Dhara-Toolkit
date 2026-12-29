#!/usr/bin/env python3
"""Build one state's LGD file from a village-wise CSV downloaded from the LGD portal.

The LGD portal has no API, so each state is downloaded by hand
(villages of a state, CSV). Then::

    python scripts/build_lgd_state.py path/to/LGD_Goa_villages_08Dec2026.csv

This copies the CSV into ``data/lgd/sources/`` and writes
``data/lgd/states/<code>_<state>.json``. Commit both. Then run the LGD tests:
``tests/unit/classification/lgd/test_golden_matches.py`` shows any change in how
existing labels match; review it and regenerate with ``LGD_GOLDEN_UPDATE=1`` if
the change is expected.

Options:
  --downloaded YYYY-MM-DD   download date (default: read from LGD's file name)
  --check                   validate and print the report; write nothing
  --force                   replace an existing state file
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

from app.services.classification.lgd_state_files import (  # noqa: E402
    LgdBuildError,
    build_state_file,
    downloaded_date_from_name,
    parse_village_csv,
    state_file_name,
)


def _index_state(code: str) -> dict | None:
    index = DATA / "states_index.json"
    if not index.is_file():
        return None
    for state in json.loads(index.read_text(encoding="utf-8")).get("revenue") or []:
        if str(state.get("state_lgd_code")) == code:
            return state
    return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("csv", type=Path)
    parser.add_argument("--downloaded")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args(argv)

    src: Path = args.csv
    if not src.is_file():
        print(f"error: {src} not found", file=sys.stderr)
        return 2
    downloaded = args.downloaded or downloaded_date_from_name(src.name)
    try:
        rows = parse_village_csv(src.read_bytes(), source=src.name)
        code = rows[0]["state_code"]
        state_name = rows[0]["state_name"]
        slug = state_file_name(code, state_name)[:-5]
        source_name = f"{slug.split('_', 1)[1]}_villages_{downloaded or 'undated'}.csv"
        data = build_state_file(
            rows, source=source_name, downloaded=downloaded, index_state=_index_state(code)
        )
    except LgdBuildError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    if _index_state(code) is None:
        print(f"warning: state code {code} ({state_name}) is not in states_index.json")
    out = DATA / "states" / state_file_name(code, state_name)
    report = data["validation"]
    print(f"{state_name} (LGD {code}), downloaded {downloaded or 'unknown'}")
    print("  counts: " + ", ".join(f"{k} {v}" for k, v in report["counts"].items()))
    for issue in report["issues"]:
        print(f"  note: {issue}")
    if args.check:
        print(f"  --check: would write {out.relative_to(ROOT)}")
        return 0
    if out.exists() and not args.force:
        print(f"error: {out.relative_to(ROOT)} exists; pass --force to replace it", file=sys.stderr)
        return 1
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    sources = DATA / "sources"
    sources.mkdir(parents=True, exist_ok=True)
    kept = sources / source_name
    if src.resolve() != kept.resolve():
        shutil.copyfile(src, kept)
    print(f"  wrote {out.relative_to(ROOT)}")
    print(f"  kept source as {kept.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
