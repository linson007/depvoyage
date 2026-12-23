"""Operator-only import. Queries never accept paths to provider artifacts."""

import argparse
import json
import sqlite3
from pathlib import Path

from .store import ADAPTERS, ingest


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("provider", choices=sorted(ADAPTERS))
    parser.add_argument("artifact", type=Path)
    parser.add_argument("--attest-snapshot", action="store_true")
    args = parser.parse_args()
    try:
        with sqlite3.connect(args.db.resolve().as_uri() + "?mode=rw", uri=True) as db:
            print(json.dumps(ingest(db, args.provider, args.artifact, attest=args.attest_snapshot), indent=2))
    except (ValueError, OSError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
