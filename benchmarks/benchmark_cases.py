"""Build labeled cases from Git history, then score impact without looking at the answers first.

mine      Pair each fix with the commit that probably caused it and a clean control. People confirm.
pairs     Convert confirmed cases for benchmark_regressions. Unreviewed cases are refused.
cochange  Given one changed Java file, predict the others that the same commit edited.
services  Compare service links with service names written in the source.
"""

import argparse
import json
import re
import sqlite3
import subprocess
from collections import defaultdict
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from benchmarks.benchmark_regressions import trace
from depvoyage import engine
from depvoyage.extractors import supported
from depvoyage.git_sources import git
from depvoyage.impact import path_nodes, traverse
from depvoyage.test_selection import exclude_from_package
from depvoyage.services import Catalog

FIX = re.compile(r"\b(?:fix(?:e[sd])?|bug|hotfix|revert(?:s|ed)?|regression|incident)\b", re.IGNORECASE)


def commits(repo, after, limit):
    """List non-merge commits after a cutoff, newest first, with modified files only."""
    raw = git(
        repo, "log", f"-n{limit}", f"--since=@{after}", "--no-merges", "--no-renames", "--diff-filter=M",
        "--name-only", "--format=%x00%H%x09%ct%x09%s", "HEAD",
    ).decode(errors="replace")  # fmt: skip
    for record in raw.split("\0")[1:]:
        header, _, names = record.partition("\n")
        sha, at, subject = header.split("\t", 2)
        yield sha, int(at), subject, [n for n in names.split("\n") if n]


def source(names):
    return [n for n in names if supported(n) and not exclude_from_package(n) and not n.endswith((".md", ".json"))]


def mine(repo, after, limit=2000, count=25):
    rows = [(sha, at, subject, source(names)) for sha, at, subject, names in commits(repo, after, limit)]
    rows = [row for row in rows if 1 <= len(row[3]) <= 10]
    known = {sha for sha, *_ in rows}
    blamed, found = set(), []
    for sha, _, subject, names in rows:
        if len(found) == count or not FIX.search(subject):
            continue
        votes = defaultdict(int)
        for entry in trace(repo, sha)["touched"]:
            if entry["path"] in names:
                for suspect, lines in entry["suspected_commits"].items():
                    votes[suspect] += lines
        ranked = sorted((s for s in votes if s in known), key=lambda s: (-votes[s], s))
        blamed.update(votes)
        if ranked:
            found.append({"fix": sha, "subject": subject[:200], "suspects": ranked[:3]})
    clean = [r for r in rows if r[0] not in blamed and not FIX.search(r[2])]
    cases = []
    used = set()
    for case in found:
        size = next(len(r[3]) for r in rows if r[0] == case["fix"])
        # Match size, so a control is not easier only because it is smaller.
        options = sorted(
            (r for r in clean if r[0] not in used), key=lambda r: (abs(len(r[3]) - size), -r[1], r[0])
        )
        if not options or case["suspects"][0] in used:
            continue
        used.update((options[0][0], case["suspects"][0]))
        cases.append(
            {
                **case,
                "introduced": case["suspects"][0],
                "clean": options[0][0],
                "expected": [],
                "reviewed": False,
                "notes": "Confirm the cause, confirm the control caused no incident, list expected findings.",
            }
        )
    return {"after_epoch": after, "commits": len(rows), "cases": cases}


def pairs(document):
    ready = [c for c in document["cases"] if c.get("reviewed") is True]
    if not ready or any(not c["expected"] for c in ready):
        raise ValueError("Review the cases and list expected findings before scoring")
    return [{k: c[k] for k in ("fix", "introduced", "clean", "expected")} for c in ready]


def related(db, path, depth):
    seeds = path_nodes(db, [path])
    _, rows, _ = traverse(db, sorted(seeds), depth, Catalog(db))
    return {fact[0] for fact in rows if fact[0].endswith(".java")} - {path}


def cochange(repo, after, count=12, limit=4000):
    """Choose commits by a fixed rule before indexing anything."""
    chosen = []
    for sha, _, _, names in commits(repo, after, limit):
        java = [n for n in source(names) if n.endswith(".java")]
        if 2 <= len(java) <= 8:
            chosen.append((sha, java))
        if len(chosen) == count:
            break
    totals = {k: {"suggested": 0, "matched": 0} for k in ("calls_1", "calls_2", "calls_3", "text")}
    actual = 0
    with closing(sqlite3.connect(":memory:")) as db:
        for sha, java in reversed(chosen):
            parent = git(repo, "rev-parse", sha + "^1").decode().strip()
            engine.index(db, repo, True, pins=[parent], java_modules=True)
            present = {p for (p,) in db.execute("SELECT path FROM files")}
            for seed in java:
                gold = set(java) - {seed}
                actual += len(gold)
                word = Path(seed).stem
                found = subprocess.run(
                    ["git", "-C", str(repo), "grep", "-lwF", word, parent, "--", "*.java"],
                    capture_output=True, text=True, check=False,
                ).stdout  # fmt: skip
                text = {line.partition(":")[2] for line in found.split("\n") if line} - {seed}
                guesses = {f"calls_{d}": related(db, seed, d) for d in (1, 2, 3)}
                guesses["text"] = {p for p in text if p in present and not exclude_from_package(p)}
                for name, guess in guesses.items():
                    guess = {p for p in guess if not exclude_from_package(p)}
                    totals[name]["suggested"] += len(guess)
                    totals[name]["matched"] += len(guess & gold)
    for row in totals.values():
        row["precision"] = round(row["matched"] / row["suggested"], 3) if row["suggested"] else None
        row["recall"] = round(row["matched"] / actual, 3) if actual else None
    return {
        "after": datetime.fromtimestamp(after, timezone.utc).date().isoformat(),
        "commits": [sha for sha, _ in chosen],
        "expected_files": actual,
        "methods": totals,
    }


def services(repo, pattern):
    """Treat a quoted service name in another service's main source as a real reference."""
    name = re.compile(r'"(?:https?://)?(' + pattern + r')(?=[":/])')
    gold = set()
    head = git(repo, "rev-parse", "HEAD").decode().strip()
    listing = git(repo, "ls-tree", "-r", "--name-only", head).decode().split("\n")
    folders = {p.partition("/")[0] for p in listing}
    with TemporaryDirectory() as temp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(temp)
        archive = subprocess.Popen(["git", "-C", str(repo), "archive", head], stdout=subprocess.PIPE)
        with archive.stdout:
            subprocess.run(["tar", "xf", "-", "-C", str(root)], stdin=archive.stdout, check=True)
        if archive.wait():
            raise ValueError("Cannot read the repository")
        for path in listing:
            if "/src/main/java/" in path and path.endswith(".java"):
                body = re.sub(r"^\s*(?://|\*).*$", "", (root / path).read_text(errors="replace"), flags=re.M)
                caller = path.partition("/")[0]
                gold.update(
                    (caller, target)
                    for target in name.findall(body)
                    if target != caller and target in folders
                )
        start = perf_counter()
        report = engine.index(db, root)
        elapsed = perf_counter() - start
        found = set()
        for path, dst in db.execute(
            "SELECT path,dst FROM edges WHERE rel IN ('http_client','feign_calls','webclient_calls')"
        ):
            for (other,) in db.execute(
                """SELECT DISTINCT path FROM edges WHERE dst=? AND rel IN ('handles','http_handler','spring_handler')
                   UNION SELECT DISTINCT path FROM edges WHERE src=? AND rel IN ('http_handler','spring_handler')""",
                (dst, dst),
            ):
                pair = (path.partition("/")[0], other.partition("/")[0])
                if pair[0] != pair[1]:
                    found.add(pair)
        unresolved = db.execute("SELECT count(*) FROM edges WHERE dst GLOB 'unresolved:*'").fetchone()[0]
    return {
        "revision": head,
        "files": report["reindexed"],
        "parse_errors": len(report["errors"]),
        "index_seconds": round(elapsed, 1),
        "expected": len(gold),
        "found": len(found),
        "matched": len(found & gold),
        "missed": sorted(gold - found)[:20],
        "extra": sorted(found - gold)[:20],
        "unresolved_calls": unresolved,
    }


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("mine", "cochange"):
        item = commands.add_parser(name)
        item.add_argument("repo", type=Path)
        item.add_argument("--after", required=True, help="Cutoff date, such as 2026-06-01")
        item.add_argument("--count", type=int, default=25 if name == "mine" else 12)
    commands.add_parser("pairs").add_argument("cases", type=Path)
    item = commands.add_parser("services")
    item.add_argument("repo", type=Path)
    item.add_argument("--pattern", required=True, help="Regular expression for a service name")
    args = parser.parse_args()
    if args.command == "pairs":
        result = pairs(json.loads(args.cases.read_bytes()))
    elif args.command == "services":
        result = services(args.repo, args.pattern)
    else:
        cutoff = int(datetime.fromisoformat(args.after).replace(tzinfo=timezone.utc).timestamp())
        result = (mine if args.command == "mine" else cochange)(args.repo, cutoff, count=args.count)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
