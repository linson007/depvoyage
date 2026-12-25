"""Suggest visible tests from an impact traversal. No runner or checkout access."""

import json
import re
from collections import defaultdict
from pathlib import PurePosixPath

TEST_NAME = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)(test_|spec_)[^/]+\.py$"
    r"|(?:[._](?:test|spec)|Tests?|Spec)\.(?:go|py|[jt]sx?|mjs|cjs|java|kt)$"
)
CODE = (".py", ".java", ".kt", ".go", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs")


def is_test(path):
    return path.endswith(CODE) and bool(TEST_NAME.search(path)) and not path.endswith("/__init__.py")


def stem(path):
    name = PurePosixPath(path).stem
    return re.sub(r"^(?:test|spec)_|(?:[._](?:test|spec)|Tests?|Spec)$", "", name).casefold()


def cochanges(db, paths):
    """Keep independent clones separate even if they share commit IDs."""
    row = db.execute("SELECT value FROM metadata WHERE key='checkout_stats'").fetchone()
    roots = (
        set(json.loads(row[0]))
        if row
        else {r.rstrip("/") for (r,) in db.execute("SELECT prefix FROM revisions")}
    )

    def checkout(path):
        directory = path.rpartition("/")[0]
        while directory and directory not in roots:
            directory = directory.rpartition("/")[0]
        return directory

    grouped = defaultdict(list)
    for path in paths:
        grouped[checkout(path)].append(path)
    for root, inputs in grouped.items():
        marks = ",".join("?" * len(inputs))
        for p, d, n in db.execute(
            f"""
            SELECT path,digest,count(DISTINCT commit_id) n FROM history JOIN files USING(path)
            WHERE commit_id IN (SELECT commit_id FROM history WHERE path IN ({marks}))
            GROUP BY path HAVING n>=2 ORDER BY n DESC,path""",
            inputs,
        ):
            if p not in inputs and checkout(p) == root:
                yield p, d, n


def recommendations(db, catalog, paths, rows, limit=20):
    """Rank references above historical association and filename conventions."""
    paths = sorted(set(paths))
    if not paths:
        return None
    ranks = {}

    def add(path, score, reason, line=1):
        ranks[path] = min(ranks.get(path, (999,)), (score, line, reason))

    for path in paths:
        if is_test(path):
            add(path, 0, "Changed test")
    for (path, line, _, rel, _), hops in rows.items():
        if is_test(path):
            add(path, 1 + hops, f"{rel} · {hops} graph step" + ("s" if hops != 1 else ""), line)

    # Limit historical and naming heuristics to explicit, small changes.
    if len(paths) <= 100:
        names = {(catalog.root(p), stem(p)) for p in paths if not is_test(p)}
        peers = {path: n for path, _, n in cochanges(db, paths)}
        for (path,) in db.execute("SELECT path FROM files WHERE error IS NULL"):
            if not is_test(path):
                continue
            if path in peers:
                add(path, 100 - min(peers[path], 20), f"Changed together in {peers[path]} commits")
            elif (catalog.root(path), stem(path)) in names:
                add(path, 110, "Matching filename in the same service")
    candidates = []
    for path in sorted(ranks, key=lambda p: (ranks[p][0], p)):
        row = db.execute("SELECT digest,error FROM files WHERE path=?", (path,)).fetchone()
        if row:
            _, line, reason = ranks[path]
            candidates.append(dict(path=path, line=line, digest=row[0], error=row[1], reason=reason))
            if len(candidates) == limit:
                break
    return dict(
        candidates=candidates,
        truncated=len(ranks) > limit,
        scope="Suggested tests only. No tests were executed. An empty list does not imply coverage.",
    )
