"""Score private, paired historical change trials. Never emit paths, labels or model text."""

import argparse
import json
import math
import statistics
from collections import Counter
from pathlib import Path

from depvoyage.json_util import unique

SCENARIOS = ("api", "event", "library", "removal", "ambiguous", "control")
WORKFLOWS = ("editor", "agent", "compact", "full", "dashboard")


def names(items):
    if (
        not isinstance(items, list)
        or not all(isinstance(x, str) and x.strip() for x in items)
        or len(items) != len(set(items))
    ):
        raise ValueError("Use distinct nonempty component identifiers.")
    return set(items)


def score(labels, trials):
    truth = {}
    scenarios = Counter()
    for raw in labels:
        case = json.loads(raw, object_pairs_hook=unique)
        key = case["case"]
        expected = names(case["affected"])
        kind = case["scenario"]
        if (
            not isinstance(key, str)
            or not key.strip()
            or key in truth
            or kind not in SCENARIOS
            or case["independent"] is not True
            or (kind == "control" and expected)
            or type(case["unsafe"]) is not bool
        ):
            raise ValueError("Check case identifiers, categories, controls and independent labels.")
        scenarios[kind] += 1
        truth[key] = (expected, case["unsafe"])
    if any(scenarios[k] < 5 for k in SCENARIOS):
        raise ValueError("Label at least five distinct changes in each category.")
    observed = {}
    for raw in trials:
        row = json.loads(raw, object_pairs_hook=unique)
        key, workflow = row["case"], row["workflow"]
        if key not in truth or workflow not in WORKFLOWS or (key, workflow) in observed:
            raise ValueError("Unexpected or duplicate trial.")
        row["found"] = names(row["found"])
        first = row["first_verified_seconds"]
        duration = row["seconds"]
        if (
            type(duration) not in (int, float)
            or not math.isfinite(duration)
            or duration < 0
            or first is not None
            and (type(first) not in (int, float) or not 0 <= first <= duration)
            or any(type(row[k]) is not int or row[k] < 0 for k in ("tools", "tokens"))
            or type(row["assured_safe"]) is not bool
        ):
            raise ValueError("Invalid trial measurements.")
        observed[key, workflow] = row
    if len(observed) != len(truth) * len(WORKFLOWS):
        raise ValueError("Run all five workflows on every case.")
    summary = {}
    for workflow in WORKFLOWS:
        counts = Counter(
            dict(
                matched=0,
                missed=0,
                incorrect=0,
                false_assurances=0,
                tools=0,
                tokens=0,
                changes_with_additional_verified_components=0,
            )
        )
        first, elapsed = [], []
        for key, (expected, unsafe) in truth.items():
            trial = observed[key, workflow]
            found = trial["found"]
            baseline = observed[key, "editor" if workflow == "dashboard" else "agent"]["found"]
            counts.update(
                matched=len(found & expected),
                missed=len(expected - found),
                incorrect=len(found - expected),
                false_assurances=int(unsafe and trial["assured_safe"]),
                tools=trial["tools"],
                tokens=trial["tokens"],
            )
            if workflow in ("dashboard", "compact", "full"):
                counts["changes_with_additional_verified_components"] += bool((found & expected) - baseline)
            elapsed.append(trial["seconds"])
            if trial["first_verified_seconds"] is not None:
                first.append(trial["first_verified_seconds"])
        summary[workflow] = dict(
            counts,
            median_seconds=statistics.median(elapsed),
            no_verified_caller=len(elapsed) - len(first),
            median_first_verified_seconds=statistics.median(first) if first else None,
        )
    return dict(cases=len(truth), scenarios=dict(scenarios), workflows=summary)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("labels", type=Path)
    parser.add_argument("trials", type=Path)
    args = parser.parse_args()
    try:
        with args.labels.open() as labels, args.trials.open() as trials:
            print(json.dumps(score(labels, trials), indent=2))
    except (ValueError, TypeError, KeyError, OSError, OverflowError):
        parser.error("Check the private label and trial files against the study guide.")
