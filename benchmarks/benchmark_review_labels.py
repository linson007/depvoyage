"""Score private, independently labeled reviews against one pinned graph. Print counts only."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path

from depvoyage import graph, json_util

FIELDS = ("services", "owners", "tests", "gaps")


def labels(raw):
    entry = json.loads(raw, object_pairs_hook=json_util.unique)
    if not isinstance(entry, dict) or set(entry) != {"paths", *FIELDS}:
        raise ValueError("Expected paths, services, owners, tests and gaps.")
    for items in entry.values():
        if (
            not isinstance(items, list)
            or any(not isinstance(item, str) or not item.strip() for item in items)
            or len(set(items)) != len(items)
        ):
            raise ValueError("Use unique non-empty strings in each array.")
    if not 1 <= len(entry["paths"]) <= 100:
        raise ValueError("Label 1–100 paths per review.")
    return entry


def score(db, lines):
    counts = {k: dict(expected=0, reported=0, matched=0) for k in FIELDS}
    controls = false_alarms = truncated = 0
    seen = set()
    for line in lines:
        entry = labels(line)
        key = frozenset(entry["paths"])
        if key in seen:
            raise ValueError("Repeated review in this snapshot.")
        seen.add(key)
        result = graph.run(db, "review_change", paths=entry["paths"])
        impact = result["impact"]
        groups = impact["groups"]
        observed = dict(
            services={row["service"] for row in groups},
            owners={owner for row in groups for owner in row["owners"]},
            tests={item["path"] for item in impact.get("tests", {}).get("candidates", [])},
            gaps=set(result["gaps"]),
        )
        truncated += bool(
            impact["next_offset"] is not None
            or impact.get("tests", {}).get("truncated")
            or not impact["complete"]
        )
        if not entry["services"]:
            controls += 1
            false_alarms += bool(observed["services"])
        for name, found in observed.items():
            expected = set(entry[name])
            counts[name]["expected"] += len(expected)
            counts[name]["reported"] += len(found)
            counts[name]["matched"] += len(found & expected)
    if not seen:
        raise ValueError("Supply at least one labeled review.")
    return dict(
        reviews=len(seen),
        no_service_controls=controls,
        controls_with_predictions=false_alarms,
        incomplete_or_truncated=truncated,
        counts=counts,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    parser.add_argument("labels", type=Path)
    args = parser.parse_args()
    with closing(sqlite3.connect(args.database.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        with args.labels.open(encoding="utf-8") as lines:
            print(json.dumps(score(db, lines), indent=2))


if __name__ == "__main__":
    main()
