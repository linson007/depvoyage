"""Reproduce the guided Commerce MCP workflow or measure synthetic inventory reads."""

import argparse
import json
import math
import resource
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from depvoyage import dashboard_browse, engine, graph, onboarding, web


def latency(samples):
    return {
        "median_ms": round(statistics.median(samples), 3),
        "p95_ms": round(sorted(samples)[math.ceil(len(samples) * 0.95) - 1], 3),
    }


def workflow(path, compact, rounds):
    config = onboarding.server(path, compact=compact)
    started = time.perf_counter()
    with subprocess.Popen(
        [config["command"], *config["args"]], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:

        def exchange(method, **params):
            request = {"jsonrpc": "2.0", "method": method, "params": params}
            if method != "notifications/initialized":
                request["id"] = 1
            proc.stdin.write((json.dumps(request) + "\n").encode())
            proc.stdin.flush()
            if "id" in request:
                line = proc.stdout.readline()
                return json.loads(line)["result"], len(line)

        def call(name, **arguments):
            data, _ = exchange("tools/call", name=name, arguments=arguments)
            if data.get("isError"):
                raise RuntimeError(data["content"])
            return json.loads(data["content"][0]["text"])

        try:
            exchange(
                "initialize",
                protocolVersion="2025-06-18",
                capabilities={},
                clientInfo={"name": "benchmark", "version": "1"},
            )
            exchange("notifications/initialized")
            listing, size = exchange("tools/list")
            setup = (time.perf_counter() - started) * 1000
            samples = []
            for _ in range(rounds):
                start = time.perf_counter()
                call("index_status")
                changed = call("list_files", query="orders/api.py")["files"][0]
                impact = call("impact_summary", paths=[changed["path"]])
                assert {g["service"] for g in impact["groups"]} == {"warehouse", "shipping"}
                for i, group in enumerate(impact["groups"]):
                    fact = group["evidence"][0]
                    source = call(
                        "file_at", path=fact["path"], revision_id=fact["digest"], line=fact["line"], count=1
                    )
                    assert "order.cancelled" in source["untrusted_lines"][0]
                    if i == 0:
                        samples.append((time.perf_counter() - start) * 1000)
        finally:
            proc.stdin.close()
            proc.wait(timeout=10)
    return {
        "compact": compact,
        "tools": len(listing["tools"]),
        "list_response_bytes": size,
        "startup_through_listing_ms": round(setup, 2),
        "calls_to_first_citation": 4,
        "verified_citations": 2 * rounds,
        "first_citation": latency(samples),
    }


def inventory(root, path, n, rounds):
    # Exercise mixed path, history and ownership costs independently of parser speed.
    for i in range(50):
        folder = root / f"svc{i}"
        folder.mkdir()
        (folder / "CODEOWNERS").write_text(f"* @group/team{i}\n")
    (root / "svc0/pub.py").write_text('def send():\n    broker.publish("event", 1)\n')
    (root / "svc1/sub.py").write_text('@broker.subscriber("event")\ndef receive(event): pass\n')

    def paths():
        for i in range(n):
            ext = ("py", "go", "java", "ts", "js")[(i // 50) % 5]
            yield f"svc{i % 50}/src/unit{i}{'_test' if i % 23 == 0 else ''}.{ext}"

    with (
        closing(sqlite3.connect(path)) as db,
        closing(sqlite3.connect(path)) as writer,
        closing(dashboard_browse.Reader()) as reader,
    ):
        db.execute("PRAGMA journal_mode=WAL")
        engine.index(db, root)
        with db:
            db.executemany(
                "INSERT INTO files VALUES(?,?,NULL)", ((p, f"{i:064x}") for i, p in enumerate(paths()))
            )
            db.executemany(
                "INSERT INTO history VALUES(?,?,?,NULL)",
                ((p, str(j), 1700000000 + j) for i, p in enumerate(paths()) for j in range(1 + i % 3)),
            )

        dashboard = web.Workspace(path.parent, demo=False, shared=path)
        dashboard.reader = reader

        def page(query=""):
            return dashboard.run("browse", "shared", args={"view": "files", "filters": {"query": query}})

        reads = {}
        for name, fn in [
            ("files", page),
            ("filtered", lambda: page("unit0_test.py")),
            ("summary", lambda: dashboard.run("summary", "shared", args={"overview": False})),
            ("impact", lambda: graph.run(db, "impact_summary", paths=["svc0/pub.py"])),
        ]:
            samples = []
            for _ in range(rounds + 1):
                start = time.perf_counter()
                result = fn()
                samples.append((time.perf_counter() - start) * 1000)
            if name == "impact":
                assert result["totals"]["services"] == 1
            reads[name] = dict(first_ms=round(samples[0], 3), **latency(samples[1:]))
        old = page("unit0_test.py")["items"][0]
        assert old["owners"] == ["team:group/team0"] and old["commits"] == 1
        with reader.snapshot(path) as (snapshot, cache):
            with writer:
                writer.execute("UPDATE files SET error='SyntaxError' WHERE path=?", (old["path"],))
            frozen = dashboard_browse.browse(
                snapshot, web.LINKS, "files", filters={"query": "unit0_test.py"}, cache=cache
            )
            assert not frozen["items"][0]["error"]
        start = time.perf_counter()
        assert page("unit0_test.py")["items"][0]["error"] == "SyntaxError"
        refresh = (time.perf_counter() - start) * 1000
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return {
        "generated": n,
        "reads": reads,
        "after_concurrent_commit_ms": round(refresh, 2),
        "peak_process_mib": round(peak / (1024**2 if sys.platform == "darwin" else 1024), 1),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--files", type=int, default=0, help="Seed this many mixed paths instead of starting MCP"
    )
    parser.add_argument("--rounds", type=int, default=20)
    args = parser.parse_args()
    if args.files < 0 or args.rounds < 1:
        parser.error("Use a positive round count and a nonnegative file count")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) / "shop"
        path = Path(tmp) / "sample.sqlite"
        root.mkdir()
        if args.files:
            data = inventory(root, path, args.files, args.rounds)
        else:
            web.sample(root)
            with closing(sqlite3.connect(path)) as db:
                engine.index(db, root, code=True)
            data = [workflow(path, compact, args.rounds) for compact in (False, True)]
        print(json.dumps(data, indent=2))


if __name__ == "__main__":
    main()
