"""Suggest visible tests from an impact traversal. No runner or checkout access."""

import json
import re
from collections import defaultdict
from pathlib import PurePosixPath

# A superset of every filename convention below. Annotated Java tests
# are added separately. Keep the query identical to the partial index.
CANDIDATE_SQL = "(instr(lower(path),'test') OR instr(lower(path),'spec') OR instr(path,'IT'))"


TEST_NAME = re.compile(
    r"(^|/)(tests?|__tests__|spec|specs)/|(^|/)(test_|spec_)[^/]+\.py$"
    r"|(?:[._](?:test|spec)|Tests?|Spec)\.(?:go|py|[jt]sx?|mjs|cjs|java|kt)$"
)
CODE = (".py", ".java", ".kt", ".go", ".js", ".ts", ".tsx", ".jsx", ".mjs", ".cjs")


JAVA_TEST_METHODS = {"Test", "ParameterizedTest", "RepeatedTest", "TestFactory", "TestTemplate"}
JAVA_TEST_DIR = re.compile(
    r"(?:^|/)(?:tests?|src/it|integration[-_]?tests?|unit[-_]?tests?|functional[-_]?tests?|"
    r"acceptance[-_]?tests?|testFixtures|androidTest|e2eTest|intTest)/",
    re.I,
)
JAVA_SUFFIX = re.compile(
    r"(?:Integration|Unit|Functional|Acceptance|Component|E2E|IT)?Tests?$|Spec$|(?<=[a-z0-9])IT(?:Case)?$"
)
JAVA_PREFIX = re.compile(r"^(?:Test|IT)(?=[A-Z])")
JAVA_HELPER = re.compile(
    r"(?:Config(?:uration)?|Fixtures?|Helpers?|Utils?|Base|Support|Factory|Data|Constants|Builder|Containers?|Initializer|Application|Resources?)$"
)


def java_tests(db):
    """Only annotated methods in the current reader's visible files."""
    return {p for (p,) in db.execute("SELECT DISTINCT path FROM bindings WHERE role='java_test'")}


def is_test(path, annotated=()):
    if path.endswith(".java"):
        if path in annotated:
            return True
        name = path.rpartition("/")[2][:-5]
        if (
            JAVA_SUFFIX.search(name)
            and not name.startswith("Abstract")
            and name not in {"BaseTest", "BaseIT"}
        ):
            return True
        return bool(
            JAVA_PREFIX.match(name) and not JAVA_HELPER.search(name) and "/src/main/" not in "/" + path
        )
    return path.endswith(CODE) and bool(TEST_NAME.search(path)) and not path.endswith("/__init__.py")


def exclude_from_package(path, annotated=()):
    return is_test(path, annotated) or bool(re.search(r"(?:^|/)(?:tests?|__tests__|testdata)/", path))


def is_support(path):
    return path.endswith(".java") and "/src/main/" not in "/" + path and bool(JAVA_TEST_DIR.search(path))


def test_info(db, path):
    methods = []
    if path.endswith(".java"):
        methods = [
            dict(annotation=annotation, name=name, line=line)
            for annotation, name, line in db.execute(
                "SELECT symbol,node,line FROM bindings WHERE path=? AND role='java_test' ORDER BY line LIMIT 21",
                (path,),
            )
        ]
    if methods:
        return dict(
            test=True,
            test_reason="Annotated Java test method",
            test_methods=methods[:20],
            more_test_methods=len(methods) > 20,
        )
    if is_test(path):
        reason = "Java test filename" if path.endswith(".java") else "Test filename or directory"
        return dict(test=True, test_reason=reason)
    if is_support(path):
        return dict(
            test=False,
            test_support=True,
            test_reason="In a Java test folder. No recognized test method or filename.",
        )
    return dict(test=False)


def stem(path):
    name = PurePosixPath(path).stem
    if path.endswith(".java"):
        return JAVA_PREFIX.sub("", JAVA_SUFFIX.sub("", name)).casefold()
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
    annotated = java_tests(db)

    def add(path, score, reason, line=1):
        ranks[path] = min(ranks.get(path, (999,)), (score, line, reason))

    for path in paths:
        if is_test(path, annotated):
            add(path, 0, "Changed test")
    for (path, line, _, rel, _), hops in rows.items():
        if is_test(path, annotated):
            link = (
                "Calls the changed code"
                if rel in {"java_calls", "py_calls", "calls", "ts_calls", "go_calls"} and hops == 1
                else "Linked to the change"
            )
            add(path, 1 + hops, f"{link} · {hops} graph step" + ("s" if hops != 1 else ""), line)

    # Limit historical and naming heuristics to explicit, small changes.
    if len(paths) <= 100:
        names = {
            (catalog.root(p), PurePosixPath(p).stem.casefold() if p.endswith(".java") else stem(p)): p
            for p in paths
            if not is_test(p, annotated)
        }
        java_names = {(root, name) for (root, name), p in names.items() if p.endswith(".java")}
        for path, target, line in db.execute(
            "SELECT path,symbol,line FROM bindings WHERE role='java_test_target'"
        ):
            if path in annotated and (catalog.root(path), target.casefold()) in java_names:
                add(path, 30, f"Spring test targets {target}", line)
        peers = {path: n for path, _, n in cochanges(db, paths)}
        # Normalization strips only prefixes and suffixes. For a single name
        # reject obvious mismatches before classifying and parsing each path.
        # Use Python casefold here too, since SQLite lower() is ASCII-only.
        targets = {name for _, name in names}
        required = next(iter(targets)) if len(targets) == 1 else None
        filenames = db.execute(
            f"SELECT path FROM files WHERE {CANDIDATE_SQL} AND (error IS NULL OR path LIKE '%.java')"
        )
        for path in annotated.union(p for (p,) in filenames):
            if path not in peers and (not targets or (required and required not in path.casefold())):
                continue
            if not is_test(path, annotated):
                continue
            if path in peers:
                add(path, 100 - min(peers[path], 20), f"Changed together in {peers[path]} commits")
            elif (name := stem(path)) in targets and (catalog.root(path), name) in names:
                match = names[catalog.root(path), name].rpartition("/")[2]
                add(path, 110, f"Matching filename for {match} in the same service")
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
