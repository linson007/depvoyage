"""Replay commit subjects against the parent revision. Report aggregate retrieval only."""

import argparse
import json
import re
import sqlite3
from collections import Counter
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks import benchmark_context
from depvoyage import behavior, engine, review
from depvoyage.git_sources import git


def history(repo, revision, count, after):
    """Use only existing production Java files. Added files have no searchable parent."""
    if not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", revision):
        raise ValueError("Pin a full Git revision")
    if git(repo, "cat-file", "-t", revision).strip() != b"commit":
        raise ValueError("Expected a commit")
    if count < 1 or after < 0:
        raise ValueError("Expected a positive sample and a nonnegative time cutoff")
    raw = git(
        repo,
        "log",
        "--first-parent",
        "-n2000",
        "--format=%H%x09%P%x09%ct%x09%s",
        revision,
        "--",
        "*/src/main/java/*.java",
        "src/main/java/*.java",
    )
    cases = []
    for line in raw.decode(errors="replace").splitlines():
        sha, parents, stamp, question = line.split("\t", 3)
        if int(stamp) <= after or not parents or not re.search(r"[^\W_]", question) or len(question) > 512:
            continue
        parent = parents.split()[0]
        paths = (
            git(
                repo,
                "diff",
                "--no-ext-diff",
                "--no-textconv",
                "--no-renames",
                "--diff-filter=M",
                "--name-only",
                "-z",
                parent,
                sha,
                "--",
            )
            .decode()
            .split("\0")
        )
        files = sorted(p for p in paths if "/src/main/java/" in "/" + p and p.endswith(".java"))
        if files:
            cases.append((sha, parent, question, files))
        if len(cases) == count:
            break
    if len(cases) < count:
        raise ValueError(f"Only {len(cases)} eligible changes. Fetch more history or lower --count.")
    return list(reversed(cases))


def methods(db, repo, parent, sha, files):
    """Score only old-side edits contained in a parsed method. Never infer future names."""
    found = set()
    for path in files:
        diff = git(
            repo,
            "--literal-pathspecs",
            "diff",
            "--unified=0",
            "--no-textconv",
            "--no-color",
            "--no-ext-diff",
            "--no-renames",
            parent,
            sha,
            "--",
            path,
        )
        for match in behavior.HUNK.finditer(diff):
            first, size = int(match[1]), int(match[2] or 1)
            if size:
                found.update(
                    f"{path}::{name}@{start}"
                    for name, start in db.execute(
                        """SELECT name,start FROM regions WHERE path=? AND kind='method' AND name!=''
                       AND start<=? AND end>=?""",
                        (path, first + size - 1, first),
                    )
                )
    return sorted(found)


def measure(repo, revision, count=10, after=0, semantic=False, k=5):
    if k < 1 or k > 25:
        raise ValueError("k must be between 1 and 25")
    strategies = ["bm25", "guided", "auto", "auto-functions"]
    if semantic:
        strategies.extend(("semantic", "hybrid", "rerank"))
    rows = []
    changes = history(repo, revision, count, after)
    flags = Counter(eligible=0, unchanged=0, unavailable=0)
    errors = head_errors = too_many = too_many_methods = too_many_sites = 0
    with TemporaryDirectory() as temp, closing(sqlite3.connect(Path(temp) / "work.sqlite")) as db:
        for sha, parent, query, files in changes:
            # Exclude the child commit, its diff, and any source outside the index from retrieval.
            result = engine.index(db, repo, True, code=True, pins=[parent], embeddings=semantic)
            errors += int(bool(result["errors"]))
            case = dict(task="commit_subject", revisions={"": parent}, query=query)
            with db:
                predictions = list(benchmark_context.retrieve(db, [case], strategies))
            sites = methods(db, repo, parent, sha, files)
            gold = sorted({site.rpartition("@")[0] for site in sites})
            too_many += int(len(files) > k)
            too_many_methods += int(len(gold) > k)
            too_many_sites += int(len(sites) > k)
            for prediction in predictions:
                prediction["gold_files"] = files
                if gold:
                    prediction["gold_functions"] = gold
                    prediction["gold_function_sites"] = sites
                rows.append(prediction)
            with closing(sqlite3.connect(":memory:")) as head:
                db.backup(head)
                updated = engine.index(head, repo, True, pins=[sha], code=True)
                head_errors += int(bool(updated["errors"]))
                with db:
                    report = review.compare(db, head)
                    scope = behavior.line_scope(db, head, repo, report["candidates"])
                    flags.update({key: len(items) for key, items in scope.items()})
    return {
        "revision": revision,
        "count": count,
        "after_epoch": after,
        "parents_with_parse_errors": errors,
        "heads_with_parse_errors": head_errors,
        "k": k,
        "more_gold_files_than_k": too_many,
        "more_gold_functions_than_k": too_many_methods,
        "more_gold_function_sites_than_k": too_many_sites,
        "review_candidates": dict(flags),
        "retrieval": benchmark_context.evaluate(rows, k),
        "scope": "First-parent commit subjects and modified production Java files. Changed pre-existing methods are proxies. No independent labels or agent outcomes.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("--revision", required=True)
    parser.add_argument("--count", type=int, default=10)
    parser.add_argument("--after", type=int, default=0)
    parser.add_argument("--semantic", action="store_true")
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    print(
        json.dumps(measure(args.repo, args.revision, args.count, args.after, args.semantic, args.k), indent=2)
    )
