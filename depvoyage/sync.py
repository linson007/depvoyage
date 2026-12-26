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

from depvoyage import engine, incidents, releases
from depvoyage.json_util import read_artifact
from depvoyage.import_traces import cluster_name, database_name, observations, telemetry_options


class TraceDirectory:
    """Cache reduced observations only. Read new or replaced exports on each poll."""

    def __init__(self, directory, environment, max_age, *, kafka_cluster=None, sql_database=None):
        self.directory = directory
        self.environment = environment
        self.max_age = max_age
        self.kafka_cluster = cluster_name(kafka_cluster) if kafka_cluster else kafka_cluster
        self.sql_database = database_name(sql_database) if sql_database is not None else None
        self.cache = {}

    def snapshot(self, now):
        current = {}
        latest = {}
        for path in sorted(self.directory.iterdir()):
            if not path.name.endswith(".json") or path.is_symlink() or not path.is_file():
                continue
            if len(current) >= 1000:
                raise ValueError("Rotate batch directory to fewer than 1001 files")
            info = path.stat()
            key = (path, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
            cached = self.cache.get(key)
            if cached is None or not cached[0] <= now < cached[1]:
                # A future sample must not eclipse the newest usable observation.
                # Reconsider this batch when the earliest excluded span becomes current.
                next_at = float("inf")

                def accept(stamp):
                    nonlocal next_at
                    if stamp > now * 10**9:
                        next_at = min(next_at, stamp / 10**9)
                        return False
                    return True

                payload = json.loads(read_artifact(path))
                rows = list(
                    observations(
                        payload,
                        self.environment,
                        strict=True,
                        kafka_cluster=self.kafka_cluster,
                        sql_database=self.sql_database,
                        accept_time=accept,
                    )
                )
                cached = (now, next_at, rows)
            current[key] = cached
            for row in cached[2]:
                pair = row["source"], row["target"], row["relation"], row.get("method", "")
                stamp = datetime.fromisoformat(row["observed_at"]).timestamp()
                if 0 <= now - stamp <= self.max_age and (pair not in latest or latest[pair][0] < stamp):
                    latest[pair] = (stamp, row)
        self.cache = current
        return b"".join(json.dumps(latest[key][1]).encode() + b"\n" for key in sorted(latest))


class IncidentDirectory(TraceDirectory):
    """Cache validated reductions by file identity. Never infer an environment."""

    def snapshot(self, now):
        current = {}
        active = set()
        for path in sorted(self.directory.iterdir()):
            if (
                path.is_symlink()
                or not path.is_file()
                or not path.name.endswith((".incident.jsonl", ".otlp.json"))
            ):
                continue
            if len(current) >= 1000:
                raise ValueError("Rotate batch directory to fewer than 1001 files")
            info = path.stat()
            key = (path, info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size)
            rows = self.cache.get(key)
            if rows is None:
                rows = []
                content = read_artifact(path).decode()
                if path.name.endswith(".otlp.json"):
                    payload = json.loads(content)
                    if not isinstance(payload, dict) or not (
                        "resourceSpans" in payload or "resourceLogs" in payload
                    ):
                        raise ValueError("Expected an OTLP trace or log export")
                    content = "\n".join(
                        json.dumps(r, separators=(",", ":"))
                        for r in incidents.convert(
                            {k: payload[k] for k in ("resourceSpans", "resourceLogs") if k in payload},
                            self.environment,
                        )
                    )
                for _, environment, _, _, at, body in incidents.records(content):
                    if environment == self.environment:
                        line = json.dumps(json.loads(body), separators=(",", ":"))
                        if len(line) > 400:
                            raise ValueError("Normalized record exceeds excerpt limit")
                        rows.append((at, line))
            current[key] = rows
            active.update((at, line) for at, line in rows if 0 <= now * 10**9 - at <= self.max_age * 10**9)
        self.cache = current
        return b"".join(line.encode() + b"\n" for _, line in sorted(active))


def refresh(
    db,
    root,
    traces=None,
    now=None,
    *,
    incident_dir=None,
    typescript=False,
    java=False,
    java_modules=False,
    java_groups=(),
    go=False,
    embeddings=False,
    code=False,
    region_chunks=False,
    scip_manifest=None,
    pins=(),
    profile=None,
    generated=None,
    checkouts=(),
):
    now = time.time() if now is None else now
    data = traces.snapshot(now) if traces else b""
    signals = incident_dir.snapshot(now) if incident_dir else b""

    def update():
        for path, content in ((engine.RUNTIME, data), (engine.INCIDENTS, signals)):
            digest = hashlib.sha256(content).hexdigest()
            old = db.execute("SELECT digest FROM files WHERE path=?", (path,)).fetchone()
            if content and old != (digest,):
                engine.store_file(db, path, content, digest)
                if db.execute("SELECT error FROM files WHERE path=?", (path,)).fetchone()[0]:
                    raise ValueError("Invalid generated observation")
            elif not content and old:
                engine.clear(db, path)

    result = engine.index(
        db,
        root,
        git_mode=True,
        runtime_update=update,
        typescript=typescript,
        java=java,
        java_modules=java_modules,
        java_groups=java_groups,
        go=go,
        embeddings=embeddings,
        code=code,
        region_chunks=region_chunks,
        scip_manifest=scip_manifest,
        pins=pins,
        profile=profile,
        generated=generated,
        checkouts=checkouts,
    )
    result["incident_records"] = signals.count(b"\n")
    result["observations"] = data.count(b"\n")
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--traces", type=Path, help="Folder of atomically published OTLP JSON files")
    telemetry_options(parser)
    parser.add_argument(
        "--incidents", type=Path, help="Folder of .incident.jsonl or .otlp.json trace and log batches"
    )
    parser.add_argument("--environment")
    parser.add_argument("--max-age", type=int, default=86400, help="Observation lifetime in seconds")
    parser.add_argument("--interval", type=int, default=60, help="Seconds between refreshes")
    parser.add_argument("--spring-profile")
    parser.add_argument("--springdoc", type=Path)
    parser.add_argument(
        "--scip-manifest", type=Path, help="Reload a revision-bound compiler manifest each refresh"
    )
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--revision", action="append", default=[])
    source.add_argument("--deployments", type=Path, help="Reload a kubectl deployment list on each refresh")
    source.add_argument("--kube-context", help="Query deployments in this kubectl context on each refresh")
    parser.add_argument("--namespace")
    parser.add_argument(
        "--checkout", action="append", default=[], help="Pin only these deployment checkouts (repeatable)"
    )
    parser.add_argument("--code", action="store_true")
    parser.add_argument(
        "--region-chunks", action="store_true", help="Align retained chunks to named source regions"
    )
    parser.add_argument("--semantic", action="store_true")
    parser.add_argument("--go", action="store_true")
    parser.add_argument("--java-modules", action="store_true")
    parser.add_argument("--java-group", action="append", default=[], help="Comma-separated Java source roots")
    parser.add_argument("--java", action="store_true")
    parser.add_argument("--typescript", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument(
        "--wal", action="store_true", help="Enable persistent WAL on a local database for concurrent readers"
    )
    args = parser.parse_args()
    if args.region_chunks and not args.code:
        parser.error("--region-chunks requires --code")
    if args.checkout and not args.namespace:
        parser.error("--checkout requires --namespace")
    if bool(args.namespace) != bool(args.deployments or args.kube_context):
        parser.error("Pair --namespace with --deployments or --kube-context")
    if bool(args.traces or args.incidents) != bool(args.environment) or min(args.interval, args.max_age) < 1:
        parser.error("Pair --traces or --incidents with --environment and use positive intervals")
    if args.kafka_cluster is not None and not args.traces:
        parser.error("Kafka observations require --traces")
    if args.sql_database is not None and not args.traces:
        parser.error("Database observations require --traces")
    traces = (
        TraceDirectory(
            args.traces,
            args.environment,
            args.max_age,
            kafka_cluster=args.kafka_cluster,
            sql_database=args.sql_database,
        )
        if args.traces
        else None
    )
    incident_dir = (
        IncidentDirectory(args.incidents, args.environment, args.max_age) if args.incidents else None
    )
    if not args.db.exists():
        args.db.touch(mode=0o600, exist_ok=False)
    if not args.root.is_dir():
        parser.error("Missing checkout directory")
    db = sqlite3.connect(args.db, timeout=20)
    failures = 0
    last_success = (
        db.execute("SELECT value FROM metadata WHERE key='refreshed_at'").fetchone()
        if db.execute("SELECT 1 FROM sqlite_master WHERE name='metadata'").fetchone()
        else None
    )
    last_success = last_success[0] if last_success else None
    try:
        if args.wal and db.execute("PRAGMA journal_mode=WAL").fetchone()[0] != "wal":
            parser.error("Cannot enable WAL on this database")
        while True:
            started = time.monotonic()
            try:
                pins = (
                    releases.discover(args.namespace, args.deployments, args.kube_context, args.checkout)
                    if args.namespace
                    else args.revision
                )
                result = refresh(
                    db,
                    args.root.resolve(),
                    traces,
                    incident_dir=incident_dir,
                    typescript=args.typescript,
                    java=args.java,
                    java_modules=args.java_modules,
                    java_groups=args.java_group,
                    go=args.go,
                    embeddings=args.semantic,
                    code=args.code,
                    region_chunks=args.region_chunks,
                    scip_manifest=args.scip_manifest,
                    pins=pins,
                    profile=args.spring_profile,
                    generated=args.springdoc,
                    checkouts=args.checkout,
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
                failures += 1
                delay = min(args.interval * 2 ** min(6, failures - 1), max(900, args.interval))
                print(
                    json.dumps(
                        {
                            "error": type(exc).__name__,
                            "action": "refresh aborted",
                            "stale": True,
                            "consecutive_failures": failures,
                            "last_success": last_success,
                            "retry_in_seconds": None if args.once else delay,
                        }
                    ),
                    file=sys.stderr,
                    flush=True,
                )
                if args.once:
                    return 1
            else:
                if args.namespace:
                    result["deployed_checkouts"] = len(pins)
                failures = 0
                delay = args.interval
                result["at"] = last_success = datetime.now(timezone.utc).isoformat()
                result["duration_ms"] = round(1000 * (time.monotonic() - started), 2)
                result["stale"] = False
                print(json.dumps(result), flush=True)
                if args.once:
                    return int(bool(result["errors"]))
            time.sleep(delay)
    except KeyboardInterrupt:
        return 0
    finally:
        db.close()


if __name__ == "__main__":
    sys.exit(main())
