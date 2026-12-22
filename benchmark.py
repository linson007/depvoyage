"""Repeatable synthetic index and dependency retrieval smoke benchmark."""

import argparse
import json
import sqlite3
import subprocess
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter

import engine


def elapsed(start):
    return round((perf_counter() - start) * 1000, 3)


def benchmark(count, queries):
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        checkout = root / "checkout"
        checkout.mkdir()
        database = root / "benchmark.sqlite"
        db = sqlite3.connect(database)
        try:

            def git(*args):
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(checkout),
                        "-c",
                        "user.name=Benchmark",
                        "-c",
                        "user.email=bench@example.org",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ],
                    check=True,
                )

            git("init", "-q")
            for n in range(count):
                (checkout / f"publisher{n}.py").write_text(
                    f'def order{n}():\n    broker.publish({{}}, topic="event{n}")\n'
                )
                (checkout / f"consumer{n}.py").write_text(
                    f'@broker.subscriber("event{n}")\ndef process():\n    requests.post("https://partner{n}.example/")\n'
                )
            git("add", ".")
            git("commit", "-qm", "initial")
            report = {"pairs": count, "queries": queries}
            for label, expected in (("cold", 2 * count), ("unchanged", 0), ("edited", 1)):
                if label == "edited":
                    with (checkout / "publisher0.py").open("a") as f:
                        f.write("# changed\n")
                    git("commit", "-qam", "one change")
                start = perf_counter()
                result = engine.index(db, checkout, True)
                report[label + "_ms"] = elapsed(start)
                if result["errors"] or result["reindexed"] != expected:
                    raise RuntimeError(result)

            latencies, sizes = [], []
            hits = predicted = 0
            for i in range(queries):
                n = i % count
                start = perf_counter()
                result = engine.query(db, f"order{n}")
                latencies.append(elapsed(start))
                sizes.append(len(json.dumps(result).encode()))
                urls = {node for node in result["node_types"] if node.startswith("url:")}
                hits += int(f"url:https://partner{n}.example/" in urls)
                predicted += len(urls)
            report.update(
                database_bytes=database.stat().st_size,
                median_ms=median(latencies),
                p95_ms=sorted(latencies)[(95 * queries - 1) // 100],
                median_response_bytes=median(sizes),
                endpoint_recall=hits / queries,
                endpoint_precision=hits / max(predicted, 1),
            )
            return report
        finally:
            db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=1000)
    parser.add_argument("--queries", type=int, default=100)
    args = parser.parse_args()
    if min(args.pairs, args.queries) < 1:
        parser.error("Use positive sizes")
    print(json.dumps(benchmark(args.pairs, args.queries), indent=2))
