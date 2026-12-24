"""Disposable Git fleet, timed refresh, parallel mixed reads and backup restoration."""

import argparse
import json
import shutil
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from math import ceil
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from depvoyage import engine, graph
from depvoyage.publish_index import reader


def commit(repo, value):
    (repo / "orders.py").write_text(f"def order_limit():\n    return {value}\n")
    subprocess.run(["git", "-C", str(repo), "add", "orders.py"], check=True)
    subprocess.run(
        [
            "git",
            "-C",
            str(repo),
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.org",
            "-c",
            "commit.gpgSign=false",
            "-c",
            "gc.auto=0",
            "-c",
            "core.hooksPath=/dev/null",
            "commit",
            "-qm",
            "fixture",
        ],
        check=True,
    )


def exercise(repos, clients, requests):
    if not 1 <= clients <= requests or repos < 1:
        raise ValueError("Use positive repository and client counts and at least one request per client")
    with TemporaryDirectory() as directory:
        root = Path(directory)
        first = root / "app0"
        subprocess.run(["git", "init", "-q", str(first)], check=True)
        commit(first, 1)
        for i in range(1, repos):
            shutil.copytree(first, root / f"app{i}", ignore=shutil.ignore_patterns("*.lock"))
        report = {"repositories": repos, "clients": clients, "requests": requests}
        path = root / "live.sqlite"
        with closing(sqlite3.connect(path)) as db:
            for stage, expected in (("cold", repos), ("unchanged", 0), ("edit", 1)):
                if stage == "edit":
                    commit(first, 2)
                start = perf_counter()
                result = engine.index(db, root, True, code=True)
                report[stage + "_ms"] = (perf_counter() - start) * 1000
                if result["errors"] or result["reindexed"] != expected:
                    raise ValueError("Unexpected work on " + stage)
            stamp = graph.run(db, "index_status")["last_completed_refresh"]
            report["refresh_age_ms"] = (
                datetime.now(timezone.utc) - datetime.fromisoformat(stamp)
            ).total_seconds() * 1000
            with closing(sqlite3.connect(root / "backup.sqlite")) as backup:
                db.backup(backup)

        def session(i):
            start = perf_counter()
            with closing(reader(path)) as db:
                graph.restrict(db, ["app" + str(i % repos)])
                result = graph.run(db, "search_code", query="order_limit")
                item = result["matches"][0]
                page = graph.run(db, "file_at", path=item["path"], revision_id=item["digest"])
                ok = item["path"] == f"app{i % repos}/orders.py" and page["untrusted_lines"][1].strip() == (
                    "return 2" if i % repos == 0 else "return 1"
                )
                if not ok:
                    raise ValueError("Unexpected scope or stale file")
            return 1000 * (perf_counter() - start)

        with ThreadPoolExecutor(max_workers=clients) as pool:
            times = sorted(pool.map(session, range(requests)))
        report.update({f"p{p}_ms": times[ceil(p * requests / 100) - 1] for p in (50, 95, 99)})
        report["bytes"] = path.stat().st_size
        start = perf_counter()
        shutil.copyfile(root / "backup.sqlite", path)
        session(0)
        report["restore_ms"] = (perf_counter() - start) * 1000
        report["verified"] = requests
        return report


def probe(path, cases, clients, allow):
    """Probe a supplied snapshot using approved read-only queries. Do not write to it."""
    if not cases or clients < 1:
        raise ValueError("Supply a nonempty read workload and a positive client count")

    def invoke(case):
        started = perf_counter()
        with closing(reader(path)) as db:
            graph.restrict(db, allow)
            db.execute("BEGIN")
            engine.require_current_index(db)
            stamp = db.execute("SELECT value FROM metadata WHERE key='refreshed_at'").fetchone()[0]
            age = (datetime.now(timezone.utc) - datetime.fromisoformat(stamp)).total_seconds() * 1000
            if age < 0:
                raise ValueError("Index timestamp is in the future")
            if case["tool"] not in graph.FUNCTIONS:
                raise ValueError("Unknown query")
            result = graph.run(db, case["tool"], **case.get("arguments", {}))
            if "expected_paths" in case:
                found = {row["path"] for row in result["matches"]}
                if found != set(case["expected_paths"]):
                    raise ValueError("Unexpected scoped results")
        return 1000 * (perf_counter() - started), age

    with ThreadPoolExecutor(max_workers=clients) as pool:
        timings = list(pool.map(invoke, cases))
    times = sorted(t for t, _ in timings)
    return {
        "requests": len(cases),
        "clients": clients,
        "verified": len(times),
        "refresh_age_ms": max(age for _, age in timings),
        **{f"p{p}_ms": times[ceil(p * len(times) / 100) - 1] for p in (50, 95, 99)},
    }


def assess(report, limits):
    metrics = {
        "refresh_age_ms",
        "cold_ms",
        "edit_ms",
        "unchanged_ms",
        "p95_ms",
        "p99_ms",
        "restore_ms",
        "bytes",
    }
    if (
        not limits
        or not set(limits) <= metrics.intersection(report)
        or any(type(v) not in (int, float) or not 0 < v < float("inf") for v in limits.values())
    ):
        raise ValueError("Supply positive upper limits for capacity metrics")
    return sorted(k for k, v in limits.items() if report[k] > v)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repos", type=int, default=200)
    parser.add_argument("--clients", type=int, default=16)
    parser.add_argument("--requests", type=int, default=400)
    parser.add_argument("--limits", type=Path)
    parser.add_argument("--db", type=Path, help="Read-only snapshot, skips synthetic indexing and recovery")
    parser.add_argument("--workload", type=Path)
    parser.add_argument("--allow", action="append")
    args = parser.parse_args()
    if bool(args.db) != bool(args.workload) or (args.allow and not args.db):
        parser.error("Use --db and --workload together for scoped reads")
    result = (
        probe(args.db, json.loads(args.workload.read_bytes()), args.clients, args.allow)
        if args.db
        else exercise(args.repos, args.clients, args.requests)
    )
    if args.limits:
        result["exceeded"] = assess(result, json.loads(args.limits.read_bytes()))
    print(json.dumps(result, indent=2))
    raise SystemExit(bool(result.get("exceeded")))
