"""Compare relationship recovery on five fictional repositories with optional external tools."""

import argparse
import json
import os
import shutil
import sqlite3
import subprocess
import time
from pathlib import Path
from statistics import median

from depvoyage import engine, graph, providers
from depvoyage.planning import MODES

ROOT = Path(__file__).resolve().parents[1]
QUESTION = "Allow partial order cancellation"
TOPIC = "topic:order.cancelled"
LISTEN = "typescript:shipping/listener.ts.listen"
HANDLER = "java:orders/OrderController.java.OrderController.cancel"
ROUTE = "route:POST /v1/orders/cancel"
WMS = "url:https://wms.example/release"
# Frozen probes use effect direction, including the reversal of handles/consumes.
EXPECTED = [
    (ROUTE, "handles", HANDLER),
    (TOPIC, "consumes", LISTEN),
    (TOPIC, "consumes", "python:warehouse/release.py.release"),
    (LISTEN, "calls", "typescript:shipping/status.ts.lookup"),
    ("python:warehouse/release.py.release", "calls", "python:warehouse/release.py.release_stock"),
    ("python:warehouse/release.py.release_stock", "calls_post", WMS),
]
NEGATIVES = [(LISTEN, "calls", HANDLER), (TOPIC, "consumes", "go:tracking/check.go.Check")]


def fixture(out, raw):
    out.mkdir(mode=0o700)
    workspace = out / "repos"
    shutil.copytree(ROOT / "demo", workspace)
    if raw:
        (workspace / "partners/contracts.depvoyage.jsonl").unlink()
    else:
        shutil.copy(ROOT / "examples/partial.depvoyage.jsonl", workspace / "partners")
    home = out / "home"
    home.mkdir()
    env = {"HOME": str(home), "PATH": os.defpath, "DO_NOT_TRACK": "1", "REPOWISE_TELEMETRY": "0"}
    for repo in sorted(workspace.iterdir()):
        for args in (["init", "-q"], ["add", "."], ["commit", "-qm", "fixture"]):
            subprocess.run(
                [
                    "git",
                    "-c",
                    "user.name=Fixture",
                    "-c",
                    "user.email=fixture@example.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                cwd=repo,
                env=env,
                check=True,
            )
    return workspace, env


def compare(db, mode):
    hits = []
    wrong = []
    for src, rel, dst in EXPECTED + NEGATIVES:
        links = graph.run(db, "explore_dependencies", query=src, mode=mode, depth=1, direction="forward")[
            "relationships"
        ]
        if any((edge["source"], edge["relation"], edge["target"]) == (src, rel, dst) for edge in links):
            if (src, rel, dst) in EXPECTED:
                hits.append(EXPECTED.index((src, rel, dst)) + 1)
            else:
                wrong.append(NEGATIVES.index((src, rel, dst)) + 1)
    durations = []
    for _ in range(15):
        start = time.perf_counter()
        impact = graph.run(db, "explore_dependencies", query=ROUTE, mode=mode, depth=12, direction="forward")
        durations.append(1000 * (time.perf_counter() - start))
    urls = {e["target"] for e in impact["relationships"] if e["target"].startswith("url:")}
    plan = graph.run(
        db, "plan_business_change", requirement=QUESTION, conditions=["paid", "before_dispatch"], mode=mode
    )
    return {
        "hits": hits,
        "false_links": wrong,
        "reachable_endpoints": sorted(urls),
        "blockers": len(plan["blockers"]),
        "assessment": plan["assessment"],
        "median_query_ms": round(median(durations), 3),
        "response_bytes": len(json.dumps(impact).encode()),
        "truncated": impact["truncated"],
    }


def benchmark(out, graphify, repowise, raw=False, typescript=False):
    workspace, env = fixture(out, raw)
    stats = {"typescript": typescript, "fixture": "raw" if raw else "curated", "imports": {}, "modes": {}}
    db = sqlite3.connect(out / "index.sqlite")
    try:
        for name, exe, cmd in [
            ("graphify", graphify, ["extract", ".", "--code-only"]),
            ("repowise", repowise, ["init", ".", "--no-prose", "--yes", "--embedder", "mock"]),
        ]:
            start = time.perf_counter()
            with (out / (name + ".log")).open("w") as log:
                subprocess.run(
                    [str(exe.resolve(strict=True)), *cmd],
                    cwd=workspace,
                    env=env,
                    stdin=subprocess.DEVNULL,
                    stdout=log,
                    stderr=subprocess.STDOUT,
                    timeout=240,
                    check=True,
                )
            stats[name + "_elapsed_s"] = round(time.perf_counter() - start, 3)
        stats["native"] = engine.index(db, workspace, git_mode=True, typescript=typescript)
        if stats["native"]["errors"]:
            raise RuntimeError(stats["native"])
        for name, path in [
            ("graphify", "graphify-out/graph.json"),
            ("repowise", ".repowise-workspace/contracts.json"),
        ]:
            stats["imports"][name] = providers.ingest(db, name, workspace / path, attest=name == "graphify")
            unchanged = providers.ingest(db, name, workspace / path, attest=name == "graphify")
            if unchanged["added"] or unchanged["removed"]:
                raise RuntimeError("Unexpected change on identical import")
        for mode in MODES:
            stats["modes"][mode] = compare(db, mode)
        (out / "results.json").write_text(json.dumps(stats, indent=2))
        return stats
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="New private output directory")
    parser.add_argument("--graphify", type=Path, required=True)
    parser.add_argument("--repowise", type=Path, required=True)
    parser.add_argument(
        "--raw", action="store_true", help="Omit the native aliases, partner policies and observations"
    )
    parser.add_argument(
        "--typescript", action="store_true", help="Use the optional TypeScript compiler baseline"
    )
    options = parser.parse_args()
    print(
        json.dumps(
            benchmark(
                options.directory.resolve(),
                options.graphify,
                options.repowise,
                options.raw,
                options.typescript,
            ),
            indent=2,
        )
    )
