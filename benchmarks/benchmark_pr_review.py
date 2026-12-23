"""Replay frozen PR seeds, scoring pre-edit and seed-only review predictions separately."""

import argparse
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


def run(cases=PR_CASES):
    rows = [replay(*case, package=case[2].partition("/")[0], focused=True) for case in cases]
    return {"pre_edit": totals(rows, False), "review": totals(rows, True), "cases": rows}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--validation", action="store_true", help="Use the second, six-PR validation sample")
    cases = PR_CASES
    if parser.parse_args().validation:
        cases = json.loads(Path(__file__).with_name("history_validation.json").read_text())
    print(json.dumps(run(cases), indent=2))
