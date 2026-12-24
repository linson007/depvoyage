"""Audit PRAXIS ground-truth groups or replay a captured cohort against exact group IDs."""

import argparse
import json
from collections import Counter
from contextlib import closing
from pathlib import Path

from depvoyage import engine, graph
from depvoyage.incidents import identifier
from depvoyage.publish_index import reader


def targets(labels):
    result = {}
    for case in labels:
        key = str(case["id"])
        groups = [g for g in case["groups"] if g.get("root_cause") is True]
        roots = {g["id"]: g["kind"] for g in groups}
        if key in result or not roots or len(roots) != len(groups):
            raise ValueError("Require unique scenario IDs and distinct root groups")
        result[key] = roots
    if not result:
        raise ValueError("Missing labels")
    return result


def audit(truth):
    counts = Counter("+".join(sorted(groups.values())) for groups in truth.values())
    return dict(scenarios=len(truth), root_kinds=dict(counts), single_service=counts["Service"])


def replay(db, truth, captures):
    """Never supply the labels, scenario ID or group mapping to the investigation."""
    cases = captures["cases"]
    mapping = captures["services"]
    if (
        not cases
        or not isinstance(mapping, dict)
        or not all(isinstance(v, str) and v for v in mapping.values())
    ):
        raise ValueError("Provide captures and a fixed service to group mapping")
    seen = set()
    results = {}
    with db:
        db.execute("BEGIN")
        engine.require_current_index(db)
        for row in cases:
            key = str(row["id"])
            pair = (row["environment"], identifier(row["trace"], 32))
            if key not in truth or key in results or pair in seen:
                raise ValueError("Use a distinct labeled scenario and trace for each capture")
            seen.add(pair)
            report = graph.run(db, "explain_root_cause", environment=pair[0], trace=pair[1])
            service = report["primary"]["service"] if report["primary"] else None
            predicted = mapping.get(service)
            exact = truth[key] == {predicted: "Service"}
            results[key] = dict(status=report["status"], service=service, predicted=predicted, exact=exact)
    return dict(
        evaluated=len(results),
        untested=sorted(truth.keys() - results.keys()),
        exact=sum(r["exact"] for r in results.values()),
        abstentions=sum(r["service"] is None for r in results.values()),
        results=results,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    parser.add_argument("--db", type=Path)
    parser.add_argument("--captures", type=Path)
    parser.add_argument("--allow", action="append")
    args = parser.parse_args()
    if bool(args.db) != bool(args.captures) or (args.allow and not args.db):
        parser.error("Use --db and --captures together for replay")
    truth = targets(json.loads(args.labels.read_bytes()))
    result = audit(truth)
    if args.db:
        with closing(reader(args.db)) as db:
            graph.restrict(db, args.allow)
            result["replay"] = replay(db, truth, json.loads(args.captures.read_bytes()))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
