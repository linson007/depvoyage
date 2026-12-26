"""Compare independent impact calls with one local PR transaction on identical synthetic data."""

import argparse
import json
import sqlite3
import statistics
import tempfile
import time
from contextlib import closing
from pathlib import Path

from depvoyage import engine, graph, pr_report


def fixture(db, count):
    with tempfile.TemporaryDirectory() as directory:
        engine.index(db, Path(directory))
    with db:
        db.executemany(
            "INSERT INTO files VALUES(?,?,NULL)",
            ((f"svc{i}/run.py", f"{i:064x}") for i in range(count)),
        )
        db.executemany(
            "INSERT INTO edges VALUES(?,?,?, ?,1)",
            (
                (f"svc{i}/run.py", f"python:svc{i}/run.py.on", "consumes", "topic:orders")
                for i in range(count)
            ),
        )


def measure(count, rounds):
    with closing(sqlite3.connect(":memory:")) as db:
        fixture(db, count)
        db.execute("BEGIN")

        def separate(**kw):
            return graph.run(db, "impact_summary", **kw)

        samples = {"separate": [], "single_traversal": []}
        nodes = ["topic:orders"]
        for i in range(rounds):
            results = []
            runs = [("separate", separate), ("single_traversal", db)]
            for name, run in runs[:: (-1 if i % 2 else 1)]:
                start = time.perf_counter()
                results.append(list(pr_report.impact_pages(run, nodes, {"detail": "files"})))
                samples[name].append(1000 * (time.perf_counter() - start))
            for pages in results:
                for page in pages:
                    page["snapshot_info"].pop("analyzed_at")
            if results[0] != results[1] or sum(len(p["groups"]) for p in results[0]) != count:
                raise RuntimeError("Impact pages differ or lost consumers")
        return dict(
            services=count,
            pages=len(results[0]),
            rounds=rounds,
            median_ms={k: round(statistics.median(v), 2) for k, v in samples.items()},
        )


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--services", type=int, default=5000)
    cli.add_argument("--rounds", type=int, default=5)
    args = cli.parse_args()
    if not 1 <= args.services <= 5000 or args.rounds < 1:
        cli.error("Use 1–5000 services and at least one round.")
    print(json.dumps(measure(args.services, args.rounds), indent=2))
