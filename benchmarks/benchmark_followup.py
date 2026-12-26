"""Score reproduction and line churn from five independently captured final reviews."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from benchmarks.benchmark_context import evaluate
from depvoyage.git_sources import git


def key(candidate):
    return tuple(candidate[k] for k in ("path", "category", "source", "relation", "target"))


def changed_line(root, old, new, candidate):
    path = candidate["path"]
    prefix = "" if "" in old else path.partition("/")[0] + "/"
    if candidate["side"] != "head" or path[len(prefix) :].startswith("@springdoc/"):
        return None
    checkout = (root / prefix).resolve(strict=True)
    if not checkout.is_relative_to(root.resolve()):
        raise ValueError("Unexpected checkout")
    a, b = old[prefix], new[prefix]
    patch = git(
        checkout,
        "--literal-pathspecs",
        "diff",
        "--no-textconv",
        "--no-ext-diff",
        "--no-renames",
        "-U0",
        a,
        b,
        "--",
        path[len(prefix) :],
    )
    if b"Binary files " in patch:
        return None
    for match in re.finditer(rb"^@@ -(\d+)(?:,(\d+))? \+", patch, re.MULTILINE):
        start, count = int(match[1]), int(match[2] or 1)
        if start <= candidate["line"] < start + count:
            return True
    return False


def comment_id(original, candidate):
    identity = [original["base_revisions"], original["head_revisions"], candidate]
    return hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()


def outcome_events(run, labels):
    """Join only explicit outcomes, never infer resolution from a disappearing draft."""
    by_id = {c["id"]: c for c in run["comments"]}
    votes = []
    seen = set()
    for row in labels:
        key = row["id"]
        if key in seen or key not in by_id:
            raise ValueError("Unknown or repeated review comment")
        seen.add(key)
        comment = by_id[key]
        for field in ("resolved", "useful", "correct"):
            if field in row:
                if type(row[field]) is not bool:
                    raise ValueError("Expected boolean outcomes")
                comment[field] = row[field]
        if "useful" in row:
            votes.append({"rule": comment["category"], "id": key, "useful": row["useful"]})
    return votes


def score(original, finals, root=None):
    if len(finals) != 5:
        raise ValueError("Supply five final reviews")
    tracked = {key(row["candidate"]) for row in original["suggestions"]}
    for report in [original, *finals]:
        if not report.get("grader_digest") or report["grader_digest"] != original["grader_digest"]:
            raise ValueError("Use the same model configuration and feedback")
        if (
            report["parse_errors"]
            or report["shadow"]["skipped"]
            or any(g["verdict"] == "abstain" for g in report["shadow"]["grades"])
        ):
            raise ValueError("Need complete, unambiguous grading runs")
        if "line_scope" in report:
            scope = report["line_scope"]
            if scope["unavailable"] or any(
                key(report["candidates"][i]) in tracked for i in scope["unchanged"]
            ):
                raise ValueError("Cannot classify suggestions excluded by changed-line filtering")
        if report["base_revisions"] != original["base_revisions"]:
            raise ValueError("Different base revisions")
        for pins in (report["base_revisions"], report["head_revisions"]):
            if (
                not pins
                or set(pins) != set(original["head_revisions"])
                or any(not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha) for sha in pins.values())
            ):
                raise ValueError("Use a consistent set of pinned checkouts")
    heads = finals[0]["head_revisions"]
    if any(report["head_revisions"] != heads for report in finals):
        raise ValueError("Different final revisions")
    approved = [{key(c) for c in report["verified"]} for report in finals]
    comments = []
    for row in original["suggestions"]:
        candidate = row["candidate"]
        times = sum(key(candidate) in run for run in approved)
        comment = {
            "id": comment_id(original, candidate),
            "category": candidate["category"],
            "reproduced_runs": times,
            "addressed": times == 0,
        }
        if root:
            comment["outdated"] = changed_line(root, original["head_revisions"], heads, candidate)
        comments.append(comment)
    return {"system": "shadow", "task": "review", "comments": comments}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("original", type=Path)
    parser.add_argument("final", nargs=5, type=Path)
    parser.add_argument("--checkouts", type=Path)
    parser.add_argument("--outcomes", type=Path, help="Exported human labels keyed by original comment ID")
    args = parser.parse_args()
    if len({path.resolve() for path in args.final}) != 5:
        parser.error("Provide five separate final reports")
    run = score(
        json.loads(args.original.read_bytes()),
        [json.loads(path.read_bytes()) for path in args.final],
        args.checkouts,
    )
    feedback = outcome_events(run, json.loads(args.outcomes.read_bytes()) if args.outcomes else [])
    print(json.dumps({"feedback": feedback, "run": run, "summary": evaluate([run])}, indent=2))
