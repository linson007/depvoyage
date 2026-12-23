"""Evaluate an explicit change against reviewed policies. Nonzero results hold a rollout."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from depvoyage import graph


def evaluate(db, requirement, conditions, capability=None):
    args = dict(requirement=requirement, conditions=conditions)
    if capability:
        args["capability"] = capability
    plan = graph.run(db, "plan_business_change", **args)
    incomplete = bool(
        plan["coverage"]["native"]["parse_errors"]
        or plan["truncated"]
        or not plan["external_systems"]
        or plan["unknowns"]
        or plan["actions"]
        or plan["alternatives"]
    )
    code = 1 if plan["blockers"] else 2 if incomplete else 0
    return code, dict(
        decision=["policy_checks_passed", "blocked", "needs_review"][code],
        blockers=plan["blockers"],
        unknowns=plan["unknowns"],
        actions=plan["actions"],
        alternatives=plan["alternatives"],
        evidence=plan["evidence"],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--conditions", action="append", default=[])
    parser.add_argument("--capability")
    parser.add_argument("requirement")
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        code, result = evaluate(db, args.requirement, args.conditions, args.capability)
    print(json.dumps(result))
    raise SystemExit(code)
