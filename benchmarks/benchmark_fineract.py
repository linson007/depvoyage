"""Replay public development cases offline. No checkout, builds, API calls or posting."""

import argparse
import hashlib
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from itertools import zip_longest
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import ci_report, cucumber, engine, graph, pr_report, review


# PR, first parent, merge, changed Git paths, feature paths.
CASES = (
    (6153, "9d1aefe619450f4044209db3380d15d8c4627e47", "355fd6fcb67f7255726ddbd94f10c66ed190b7db", 3, 0),
    (6334, "0984841c1229e99e82d540f6b501ec73418d648d", "ef8ae79d4e39cca9a503a19e62b94efc6c7140e2", 4, 4),
    (6349, "bc7854d51ecc3ecbe33999e2bda14d23cb874e20", "f1379a5dc4e1392b51f75eb6c5400f214f426e37", 11, 1),
    (6350, "543ac2ebe1b9b0bd1ef5405cc335a0ae9ed7d962", "57ae40de9312c9e732a4d3358d90e3d04ce60901", 1, 0),
    (6869, "6bc104910ffa263e9324f7bef8cde29bf1abdff7", "74473bf4d566350d814c62826b00b4876aa50780", 3, 0),
    (7155, "d9f7d8a2a12aa057857bc275c3d20e112e15eee6", "ee03ad63d8f343e188323bdf5fc0b00256e07264", 7, 0),
)


def check(condition, message):
    if not condition:
        raise ValueError(message)


def git(repo, *args):
    return subprocess.check_output(["git", "--no-replace-objects", "-C", str(repo), *args])


def verify_steps(repo, sha, db, side):
    """Check returned citations against Git bytes and the local retained-source reader."""
    blobs = {}
    seen = set()
    for feature in side["files"]:
        data = git(repo, "show", sha + ":" + feature["path"])
        check(hashlib.sha256(data).hexdigest() == feature["digest"], "Feature digest mismatch")
        lines = data.decode("utf-8-sig").splitlines()
        for item in feature["steps"]:
            check(
                lines[item["line"] - 1].strip().split()[0] in cucumber.KEYWORDS | {"*"}, "Invalid step line"
            )
            for loc in item["definitions"]:
                path = loc["path"]
                key = (path, loc["line"])
                if key in seen:
                    continue
                seen.add(key)
                if path not in blobs:
                    data = git(repo, "show", sha + ":" + path)
                    check(hashlib.sha256(data).hexdigest() == loc["digest"], "Definition digest mismatch")
                    blobs[path] = data.decode().splitlines()
                line = blobs[path][loc["line"] - 1]
                hit = graph.run_tool(db, "get_evidence", loc, retained=True)
                check("@" in line and hit["untrusted_excerpt"] == line[:400], "Invalid Java citation")
    return len(seen)


def verify(repo, base, head, case):
    number, before, after, total, omitted = case
    paths = {
        p.decode()
        for p in git(repo, "diff", "--no-renames", "--name-only", "-z", before, after, "--").split(b"\0")
        if p
    }
    features = {p for p in paths if p.endswith(".feature")}
    check((len(paths), len(features)) == (total, omitted), "Reference diff changed")
    with base, head:
        diff = review.compare(base, head)
        check(set(diff["changed"]) == paths - features, "Indexed paths differ from the Git diff")
    with base, head:
        report = pr_report.build(base, head, head)
        check(
            report["base_revisions"] == {"": before} and report["head_revisions"] == {"": after},
            "Revision mismatch",
        )
        check(
            report["path_coverage"] == dict(git=total, reviewed=total - omitted, omitted=omitted),
            "Wrong coverage",
        )
        check(report["incomplete"] == (["unreviewed_paths"] if omitted else []), "Unexpected review gaps")
        check(ci_report.held(report) == bool(omitted), "Wrong gate outcome")
        candidates = report["candidates"]
        check(len(candidates) == (2 if number == 7155 else 0), "Unexpected contract count")
        for item in candidates:
            line = git(repo, "show", after + ":" + item["path"]).decode().splitlines()[item["line"] - 1]
            check(
                item["category"] == "added_field"
                and item["target"].endswith(".customData")
                and "customData" in line,
                "Wrong Avro evidence",
            )
        hints = cucumber.compare(repo, base, head, report)
        out = {}
        for side, details in hints.items():
            sha, db = (before, base) if side == "base" else (after, head)
            check({i["path"] for i in details["files"]} == features, "Missing feature side")
            verified = verify_steps(repo, sha, db, details)
            expected = {
                6334: {"base": (1781, 96), "head": (1781, 96)},
                6349: {"base": (73, 26), "head": (166, 31)},
            }
            lines, sites = expected[number][side]
            check(details["counts"] == {"inferred": lines} and verified == sites, "Step coverage changed")
            out[side] = dict(
                steps=details["counts"],
                verified_definition_lines=verified,
                unsupported_definitions=details["unsupported_definitions"],
            )
        check(bool(out) == bool(features), "Missing Cucumber hints")
        return dict(
            pr=number,
            coverage=report["path_coverage"],
            held=ci_report.held(report),
            candidates=len(candidates),
            cucumber=out,
        )


def replay(repo, cases=CASES):
    for _, before, after, _, _ in cases:
        check(git(repo, "rev-parse", after + "^1").decode().strip() == before, "Wrong first parent")
    with (
        TemporaryDirectory() as tmp,
        closing(sqlite3.connect(Path(tmp) / "base.sqlite")) as base,
        closing(sqlite3.connect(Path(tmp) / "head.sqlite")) as head,
    ):
        for case in cases:
            for sha in case[1:3]:
                result = engine.index(head, repo, git_mode=True, code=True, pins=[sha])
                check(not result["errors"], "Unexpected parse failure")
                if sha == case[1]:
                    head.backup(base)
            yield verify(repo, base, head, case)


TIP = "c9fdd9e5541d499a4350437adb8ba1df03e1b7a4"


def verify_history(repo, older, newer):
    """Thirty consecutive first-parent changes, independent of the six pilot cases."""
    revisions = git(repo, "rev-list", "--first-parent", "--max-count=31", TIP).decode().splitlines()[::-1]
    check(
        len(revisions) == 31 and revisions[0] == "25f3aa41501c88865836b89d0d5d93632367efd4",
        "Fetch the complete history sample",
    )
    check(not set(revisions) & {row[2] for row in CASES}, "Overlapping change samples")

    def pin(db, sha):
        result = engine.index(db, repo, git_mode=True, code=True, pins=[sha])
        check(not result["errors"], "Unexpected parse failure")

    pin(older, revisions[0])
    older.backup(newer)
    for start, end in zip(revisions, revisions[1:]):
        pin(newer, end)
        paths = {
            p.decode()
            for p in git(repo, "diff", "--no-renames", "--name-only", "-z", start, end, "--").split(b"\0")
            if p
        }
        # Only the root build.gradle is a package manifest in this sample.
        # The auxiliary Gradle script and workflow YAML stay outside coverage.
        expected = {
            p
            for p in paths
            if p == "build.gradle"
            or p.endswith((".java", "/application.properties", "/application-test.properties"))
        }
        with older, newer:
            diff = review.compare(older, newer)
            check(set(diff["changed"]) == expected, "Unexpected indexed paths at " + end)
            for path in expected:
                for sha, db in ((start, older), (end, newer)):
                    digest = db.execute("SELECT digest FROM files WHERE path=?", (path,)).fetchone()
                    if git(repo, "ls-tree", sha, "--", path):
                        data = git(repo, "show", sha + ":" + path)
                        check(digest == (hashlib.sha256(data).hexdigest(),), "Content mismatch at " + sha)
                    else:
                        check(digest is None, "Deleted file still indexed")
        with older, newer:
            report = pr_report.build(older, newer, newer)
            check(
                report["base_revisions"] == {"": start} and report["head_revisions"] == {"": end},
                "Wrong snapshot",
            )
            check(
                report["path_coverage"]
                == dict(git=len(paths), reviewed=len(expected), omitted=len(paths - expected)),
                "Git coverage mismatch",
            )
            check(
                ("unreviewed_paths" in report["incomplete"]) == bool(paths - expected),
                "Missing or unexpected path warning",
            )
            check(not paths - expected or ci_report.held(report), "Incomplete coverage passed gate")
            yield dict(
                base=start,
                head=end,
                coverage=report["path_coverage"],
                held=ci_report.held(report),
                incomplete=report["incomplete"],
                candidates=len(report["candidates"]),
            )
        older, newer = newer, older
    with closing(sqlite3.connect("")) as cold:
        pin(cold, TIP)
        for table, columns in (
            ("files", 3),
            ("edges", 5),
            ("bindings", 5),
            ("excerpts", 3),
            ("words", 3),
            ("git_inventory", 3),
            ("history", 4),
            ("changes_at_head", 5),
        ):
            query = f"SELECT * FROM {table} ORDER BY " + ",".join(map(str, range(1, columns + 1)))
            check(
                all(a == b for a, b in zip_longest(older.execute(query), cold.execute(query))),
                "Clean and incremental " + table + " differ",
            )
        chunks = """SELECT path,start,header,body FROM chunks JOIN code_search ON code_search.rowid=id
                    ORDER BY path,start"""
        check(
            all(a == b for a, b in zip_longest(older.execute(chunks), cold.execute(chunks))),
            "Clean and incremental search sources differ",
        )
        check(pin_unchanged(older, repo), "Unchanged refresh rewrote files")


def pin_unchanged(db, repo):
    result = engine.index(db, repo, git_mode=True, code=True, pins=[TIP])
    return not (result["reindexed"] or result["removed"] or result["errors"])


def history(repo):
    with (
        TemporaryDirectory() as tmp,
        closing(sqlite3.connect(Path(tmp) / "left.sqlite")) as older,
        closing(sqlite3.connect(Path(tmp) / "right.sqlite")) as newer,
    ):
        yield from verify_history(repo, older, newer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path, help="Local Fineract Git root with all pinned commits")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reverse", action="store_true")
    mode.add_argument(
        "--recent", action="store_true", help="Verify 30 later changes, then compare a fresh build"
    )
    parser.add_argument("--commits", action="store_true", help="Print required merge IDs only")
    args = parser.parse_args()
    cases = CASES[::-1] if args.reverse else CASES
    if args.commits:
        print(TIP if args.recent else " ".join(row[2] for row in cases))
        return
    results = []
    for result in history(args.repo.resolve()) if args.recent else replay(args.repo.resolve(), cases):
        print("Verified", result.get("pr", result.get("head")), file=sys.stderr, flush=True)
        results.append(result)
    print(json.dumps(results, indent=2))


if __name__ == "__main__":
    main()
