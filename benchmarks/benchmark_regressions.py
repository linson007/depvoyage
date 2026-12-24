"""Trace deleted lines to candidate commits, then replay manually labeled review pairs."""

import argparse
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path

from depvoyage import engine, review
from depvoyage.git_sources import git


def commit(repo, sha):
    if not isinstance(sha, str) or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", sha):
        raise ValueError("Use a full commit ID")
    if git(repo, "cat-file", "-t", sha).strip() != b"commit":
        raise ValueError("Expected a commit")
    return git(repo, "rev-parse", sha + "^1").decode().strip()


def trace(repo, fix):
    parent = commit(repo, fix)
    results = []
    opts = ("--no-ext-diff", "--no-textconv", "--no-renames")
    paths = git(repo, "diff", *opts, "--name-only", "-z", parent, fix).split(b"\0")
    for raw in paths:
        if not raw:
            continue
        path = raw.decode()
        diff = git(repo, "--literal-pathspecs", "diff", *opts, "-U0", parent, fix, "--", path)
        suspects = Counter()
        for match in re.finditer(rb"^@@ -(\d+)(?:,(\d+))? \+", diff, re.MULTILINE):
            start = int(match[1])
            count = int(match[2] or 1)
            if not count:
                continue
            lines = git(repo, "blame", "--line-porcelain", "-L", f"{start},+{count}", parent, "--", path)
            suspects.update(
                s.decode() for s in re.findall(rb"^([a-f0-9]{40,64}) \d+ \d+", lines, re.MULTILINE)
            )
        results.append({"path": path, "suspected_commits": dict(suspects.most_common())})
    return {"fix": fix, "parent": parent, "touched": results}


def inspect_change(repo, sha, guards=False):
    parent = commit(repo, sha)
    with closing(sqlite3.connect(":memory:")) as base, closing(sqlite3.connect(":memory:")) as head:
        engine.index(base, repo, True, pins=[parent], code=guards)
        base.backup(head)
        engine.index(head, repo, True, pins=[sha], code=guards)
        report = review.compare(base, head, guards=guards)
        if report["parse_errors"]:
            raise ValueError("Parse errors in historical review")
        return sorted({(c["path"], c["category"]) for c in report["candidates"]})


def replay(repo, pairs, cutoff, guards=False):
    seen = set()
    rows = []
    if not pairs:
        raise ValueError("Expected reviewed pairs")
    for pair in pairs:
        fix, bad, clean = (pair[k] for k in ("fix", "introduced", "clean"))
        for sha in (bad, clean, fix):
            commit(repo, sha)
            if sha in seen or int(git(repo, "show", "-s", "--format=%ct", sha)) <= cutoff:
                raise ValueError("Commit reused or outside time split")
            seen.add(sha)
        if git(repo, "merge-base", bad, fix).decode().strip() != bad:
            raise ValueError("Fix must descend from the labeled introduction")
        expected = {(item["path"], item["category"]) for item in pair["expected"]}
        if not expected:
            raise ValueError("Need at least one labeled regression")
        for sha, gold in ((bad, expected), (clean, set())):
            hits = set(inspect_change(repo, sha, guards))
            rows.append(
                {
                    "commit": sha,
                    "clean": sha == clean,
                    "matches": sorted(hits & gold),
                    "missed": sorted(gold - hits),
                    "unmatched": sorted(hits - gold),
                }
            )
    tp = sum(len(r["matches"]) for r in rows)
    fp = sum(len(r["unmatched"]) for r in rows)
    fn = sum(len(r["missed"]) for r in rows)
    return {
        "pairs": len(pairs),
        "after_epoch": cutoff,
        "runs": rows,
        "precision": tp / (tp + fp) if tp + fp else None,
        "recall": tp / (tp + fn),
        "clean_false_alarms": sum(bool(r["unmatched"]) for r in rows if r["clean"]),
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--fix")
    source.add_argument("--pairs", type=Path)
    parser.add_argument("--after", type=int, help="Exclusive committer time cutoff in Unix seconds")
    parser.add_argument("--guards", action="store_true")
    args = parser.parse_args()
    if bool(args.pairs) != (args.after is not None):
        parser.error("Use --after with --pairs only")
    result = (
        trace(args.repo, args.fix)
        if args.fix
        else replay(args.repo, json.loads(args.pairs.read_bytes()), args.after, args.guards)
    )
    print(json.dumps(result, indent=2))
