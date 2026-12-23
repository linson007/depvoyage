"""Repeatable synthetic index and dependency retrieval smoke benchmark."""

import argparse
import json
import sqlite3
import subprocess
from pathlib import Path
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from depvoyage import engine, git_sources


def elapsed(start):
    return round((perf_counter() - start) * 1000, 3)


def benchmark(count, queries, repos=1):
    if not 1 <= repos <= count:
        raise ValueError("Expected one or more repositories up to the pair count")
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        checkout = root / "checkout"
        checkout.mkdir()
        roots = [checkout] if repos == 1 else [checkout / f"service{i}" for i in range(repos)]
        database = root / "benchmark.sqlite"
        db = sqlite3.connect(database)
        try:

            def git(repo, *args):
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repo),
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

            for repo in roots:
                repo.mkdir(exist_ok=True)
                git(repo, "init", "-q")
            for n in range(count):
                (roots[n % repos] / f"publisher{n}.py").write_text(
                    f'def order{n}():\n    broker.publish({{}}, topic="event{n}")\n'
                )
                (roots[(n + 1) % repos] / f"consumer{n}.py").write_text(
                    f'@broker.subscriber("event{n}")\ndef process():\n    requests.post("https://partner{n}.example/")\n'
                )
            for repo in roots:
                git(repo, "add", ".")
                git(repo, "commit", "-qm", "initial")
            report = {"repositories": repos, "pairs": count, "queries": queries}
            read_blobs = git_sources.blobs

            def counted(repo, entries):
                nonlocal reads
                for name, data in read_blobs(repo, entries):
                    reads += int(data is not None)
                    yield name, data

            for label, expected in (("cold", 2 * count), ("unchanged", 0), ("edited", 1)):
                if label == "edited":
                    with (roots[0] / "publisher0.py").open("a") as f:
                        f.write("# changed\n")
                    git(roots[0], "commit", "-qam", "one change")
                reads = 0
                with patch.object(git_sources, "blobs", counted):
                    start = perf_counter()
                    result = engine.index(db, checkout, True)
                    duration = elapsed(start)
                report[label + "_blob_reads"] = reads
                report[label + "_reindexed"] = result["reindexed"]
                if reads != expected:
                    raise RuntimeError(f"{label} read {reads} blobs, expected {expected}")
                report[label + "_ms"] = duration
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
            if hits != queries or predicted != queries:
                raise RuntimeError(report)
            return report
        finally:
            db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--pairs", type=int, default=1000)
    parser.add_argument("--queries", type=int, default=100)
    parser.add_argument("--repos", type=int, default=1)
    args = parser.parse_args()
    if min(args.pairs, args.queries, args.repos) < 1 or args.repos > args.pairs:
        parser.error("Use positive sizes with at most one repository per pair")
    print(json.dumps(benchmark(args.pairs, args.queries, args.repos), indent=2))
