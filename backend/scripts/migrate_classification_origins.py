"""Tag ``origin`` on stored classification entries (idempotent).

Usage (from backend/):
    python -m scripts.migrate_classification_origins            # dry run (default)
    python -m scripts.migrate_classification_origins --apply    # write tags
    python -m scripts.migrate_classification_origins --report out.json
"""
from __future__ import annotations

import argparse
import json
import sys


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write tags (default: dry run)")
    parser.add_argument("--report", help="write the JSON report to this path")
    args = parser.parse_args(argv)

    from app.db.session import session_scope
    from app.services.classification.origin_migration import run_origin_migration

    with session_scope() as session:
        report = run_origin_migration(session, dry_run=not args.apply)

    text = json.dumps(report, indent=2, ensure_ascii=False, default=str)
    if args.report:
        with open(args.report, "w", encoding="utf-8") as fh:
            fh.write(text)
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
