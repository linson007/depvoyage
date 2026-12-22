"""Refresh local Git snapshots and optional OTLP export batches atomically."""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import engine
from import_traces import observations


class TraceDirectory:
    """Cache reduced observations only. Read new or replaced exports on each poll."""

    def __init__(self, directory, environment, max_age):
        self.directory = directory
        self.environment = environment
        self.max_age = max_age
        self.cache = {}

    def snapshot(self, now):
        current = {}
        latest = {}
        for path in sorted(self.directory.iterdir()):
            if not path.name.endswith(".json") or path.is_symlink() or not path.is_file():
                continue
            info = path.stat()
            key = (path, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
            rows = self.cache.get(key)
            if rows is None:
                payload = json.loads(path.read_bytes())
                rows = list(observations(payload, self.environment, strict=True))
            current[key] = rows
            for row in rows:
                pair = row["source"], row["target"]
                stamp = datetime.fromisoformat(row["observed_at"]).timestamp()
                if 0 <= now - stamp <= self.max_age and (pair not in latest or latest[pair][0] < stamp):
                    latest[pair] = (stamp, row)
        self.cache = current
        return b"".join(json.dumps(latest[key][1]).encode() + b"\n" for key in sorted(latest))


def refresh(db, root, traces=None, now=None, *, typescript=False, java=False, go=False, embeddings=False):
    data = traces.snapshot(time.time() if now is None else now) if traces else b""
    digest = hashlib.sha256(data).hexdigest()

    def update():
        old = db.execute("SELECT digest FROM files WHERE path=?", (engine.RUNTIME,)).fetchone()
        if data and old != (digest,):
            engine.store_file(db, engine.RUNTIME, data, digest)
            if db.execute("SELECT error FROM files WHERE path=?", (engine.RUNTIME,)).fetchone()[0]:
                raise ValueError("Invalid generated observation")
        elif not data and old:
            engine.clear(db, engine.RUNTIME)

    result = engine.index(
        db,
        root,
        git_mode=True,
        runtime_update=update,
        typescript=typescript,
        java=java,
        go=go,
        embeddings=embeddings,
    )
    result["observations"] = data.count(b"\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--traces", type=Path, help="Folder of atomically published OTLP JSON files")
    parser.add_argument("--environment")
    parser.add_argument("--max-age", type=int, default=86400, help="Observation lifetime in seconds")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between refreshes")
    parser.add_argument("--semantic", action="store_true")
    parser.add_argument("--go", action="store_true")
    parser.add_argument("--java", action="store_true")
    parser.add_argument("--typescript", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if bool(args.traces) != bool(args.environment) or min(args.interval, args.max_age) < 1:
        parser.error("Pair --traces with --environment and use positive intervals")
    traces = TraceDirectory(args.traces, args.environment, args.max_age) if args.traces else None
    if not args.db.exists():
        args.db.touch(mode=0o600, exist_ok=False)
    db = sqlite3.connect(args.db)
    try:
        while True:
            try:
                result = refresh(
                    db,
                    args.root.resolve(),
                    traces,
                    typescript=args.typescript,
                    java=args.java,
                    go=args.go,
                    embeddings=args.semantic,
                )
            except (
                OSError,
                sqlite3.Error,
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                OverflowError,
                RecursionError,
                subprocess.SubprocessError,
            ) as exc:
                print(
                    json.dumps({"error": type(exc).__name__, "action": "refresh aborted"}),
                    file=sys.stderr,
                    flush=True,
                )
                if args.once:
                    return 1
            else:
                result["at"] = datetime.now(timezone.utc).isoformat()
                print(json.dumps(result), flush=True)
                if args.once:
                    return int(bool(result["errors"]))
            time.sleep(args.interval)
    except KeyboardInterrupt:
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
