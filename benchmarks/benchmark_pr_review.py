"""Replay frozen PR seeds, scoring pre-edit and seed-only review predictions separately."""

import json
from pathlib import Path

from benchmarks.benchmark_holdout import replay

PR_CASES = json.loads(Path(__file__).with_name("history_holdout.json").read_text())


def totals(rows, review):
    counts = {"actual": 0, "predictions": 0, "hits": 0}
    for row in rows:
        counts["actual"] += len(row["actual"])
        result = row["seed_review"] if review else row
        counts["predictions"] += len(result["predicted"])
        counts["hits"] += len(result["hits"])
    return counts


def run():
    rows = [replay(*case) for case in PR_CASES]
    return {"pre_edit": totals(rows, False), "review": totals(rows, True), "cases": rows}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
