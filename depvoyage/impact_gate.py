"""Evaluate an explicit change against reviewed policies. Nonzero results hold a rollout."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from depvoyage import graph, services


COVERAGE_ACTION = "Resolve coverage gaps and inspect omitted paths."


def evaluate(db, requirement, conditions, capability=None, *, paths=(), strict=False):
    """Hold on parse errors in reached or changed services. Report errors elsewhere."""
    args = dict(requirement=requirement, conditions=conditions)
    if capability:
        args["capability"] = capability
    plan = graph.run(db, "plan_business_change", **args)
    catalog = services.Catalog(db)
    roots = {catalog.root(path) for path in [*plan["affected_files"], *paths]}
    errors = [
        catalog.root(path) in roots
        for (path,) in db.execute("SELECT path FROM files WHERE error IS NOT NULL")
    ]
    in_scope = len(errors) if strict or not roots else sum(errors)
    if not in_scope and not plan["truncated"]:
        plan["actions"] = [action for action in plan["actions"] if action != COVERAGE_ACTION]
    incomplete = bool(
        in_scope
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
        parse_errors={"in_scope": in_scope, "elsewhere": len(errors) - in_scope},
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--conditions", action="append", default=[])
    parser.add_argument("--capability")
    parser.add_argument("--path", action="append", default=[], help="Indexed path touched by the change")
    parser.add_argument("--strict", action="store_true", help="Hold on any parse error in the index")
    parser.add_argument("requirement")
    args = parser.parse_args()
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        code, result = evaluate(
            db, args.requirement, args.conditions, args.capability, paths=args.path, strict=args.strict
        )
    print(json.dumps(result))
    raise SystemExit(code)
