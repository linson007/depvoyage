"""Publish a read-only replica from trusted, disjoint Git index shards."""

import argparse
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine

TABLES = (
    "revisions",
    "changes_at_head",
    "occurrences",
    "spring_specs",
    "files",
    "excerpts",
    "edges",
    "bindings",
    "words",
    "regions",
    "flows",
    "incidents",
    "concepts",
    "call_gaps",
)
MARKER = "depvoyage-replica-v1"


def reader(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


def merge(out, shards):
    expected = None
    prefixes = set()
    oldest = None
    for path in shards:
        with closing(reader(path)) as db:
            db.execute("BEGIN")
            engine.require_current_index(db)
            metadata = dict(db.execute("SELECT key,value FROM metadata"))
            stamp = metadata.pop("refreshed_at")
            oldest = min(oldest, stamp) if oldest else stamp
            roots = {p for (p,) in db.execute("SELECT prefix FROM revisions")}
            if (
                not roots
                or "" in roots
                or roots & prefixes
                or metadata.get("mode") != "git"
                or metadata.get("source_search") == "1"
                or "replica" in metadata
                or expected is not None
                and expected != metadata
            ):
                raise ValueError("Expected compatible, disjoint multi-checkout Git indexes")
            if db.execute(
                "SELECT 1 FROM files WHERE error IS NOT NULL OR path LIKE '@%/%' LIMIT 1"
            ).fetchone():
                raise ValueError("Resolve parse errors or remove generated runtime snapshots first")
            if (
                db.execute(
                    "SELECT 1 FROM sqlite_master WHERE type='table' AND name='provider_links'"
                ).fetchone()
                and db.execute("SELECT 1 FROM provider_links LIMIT 1").fetchone()
            ):
                raise ValueError("Use native shards without provider imports")
            expected = metadata
            prefixes.update(roots)
            for table in TABLES:
                rows = db.execute(f"SELECT * FROM {table}")
                params = ",".join("?" for _ in rows.description)
                out.executemany(f"INSERT INTO {table} VALUES({params})", rows)
    if not expected:
        raise ValueError("Provide at least one shard")
    engine.py_links.resolve_exports(out)
    engine.http_links.resolve(out)
    engine.spring_links.resolve(out)
    out.execute("DELETE FROM metadata")
    out.executemany(
        "INSERT INTO metadata VALUES(?,?)", dict(expected, refreshed_at=oldest, replica=MARKER).items()
    )
    return len(prefixes)


def publish(output, shards):
    if output.is_symlink() or output.resolve() in {p.resolve() for p in shards}:
        raise ValueError("Use a separate replica destination")
    if output.exists():
        with closing(reader(output)) as current:
            if current.execute("SELECT value FROM metadata WHERE key='replica'").fetchone() != (MARKER,):
                raise ValueError("Refusing to replace a non-replica")
    with TemporaryDirectory(dir=output.parent) as tmp:
        pending = Path(tmp) / "index"
        pending.touch(mode=0o600)
        with closing(sqlite3.connect(pending)) as db:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            engine.index(db, empty)
            with db:
                count = merge(db, shards)
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Index integrity check failed")
        if any(Path(str(output) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")):
            raise ValueError("Destination must have no active writer or SQLite sidecars")
        with pending.open("rb") as stream:
            os.fsync(stream.fileno())
        pending.replace(output)
        directory = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("shards", nargs="+", type=Path)
    args = parser.parse_args()
    print(publish(args.output, args.shards))
