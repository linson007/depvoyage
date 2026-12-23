"""Score frozen Python sites and predict production co-changes from first-parent snapshots."""

import argparse
import ast
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, git_sources, graph

LABELS = json.loads(Path(__file__).with_name("holdout.json").read_text())
# Project, merged PR, seed, first parent, merged revision.
HISTORY = [
    (
        "flask",
        5637,
        "src/flask/app.py",
        "10bdf61a0f751f3cb000f8f8ac5ac5b4bb535677",
        "7b21d43d4c763b874bc86d4c2d69a48ee492dc22",
    ),
    (
        "flask",
        5812,
        "src/flask/ctx.py",
        "330123258e8c3dc391cbe55ab1ed94891ca83af3",
        "adf363679da2d9a5ddc564bb2da563c7ca083916",
    ),
    (
        "requests",
        7328,
        "src/requests/sessions.py",
        "cbce031327be4f1b4b5fd041ff4dcaa8efa2ce53",
        "ef439eb779c1eba7cbdeeeb302b11e1e061b4b7d",
    ),
    (
        "httpx",
        3116,
        "httpx/_client.py",
        "df5345140e09ac6c2de0d9589bcd6f3e31c6aa3f",
        "6d852d319acd5d97caf14037dff15ede04b37542",
    ),
]


def calls(db):
    return db.execute("""
        SELECT r.path,r.line,d.node,d.path FROM bindings r JOIN bindings d ON d.symbol=r.symbol
        WHERE r.role IN ('py_calls','py_receiver') AND d.role='definition'
        UNION SELECT path,line,dst,path FROM edges WHERE rel='calls'
    """)


def score(db, sites):
    targets = {}
    for path, line, node, _ in calls(db):
        targets.setdefault((path, line), set()).add(node)
    hits, negatives, misses = 0, [], []
    for path, line, expected, distractor in sites:
        found = targets.get((path, line), set())
        if "python:" + expected in found:
            hits += 1
        else:
            misses.append(f"{path}:{line}")
        if "python:" + distractor in found:
            negatives.append(f"{path}:{line}")
    return {"sites": len(sites), "hits": hits, "misses": misses, "distractor_hits": negatives}


def predict(db, seed, package=None):
    if not db.execute("SELECT 1 FROM files WHERE path=?", (seed,)).fetchone():
        raise ValueError(f"Missing seed {seed}")
    return {
        other
        for src, _, _, dst in calls(db)
        for a, other in ((src, dst), (dst, src))
        if a == seed and other != seed and other.startswith((package or seed.rpartition("/")[0]) + "/")
    }


def fetch(repo, project, sha):
    slug = LABELS[project]["repo"] if project in LABELS else project
    git_sources.git(
        repo,
        "fetch",
        "-q",
        "--no-tags",
        "--depth=1",
        f"https://github.com/{slug}.git",
        sha,
    )


def declarations(body):
    """Ignore location-only edits. Preserve changes to class bodies and individual methods."""
    tree = ast.parse(body)
    functions = (ast.FunctionDef, ast.AsyncFunctionDef)
    result = {}
    for item in tree.body:
        if isinstance(item, (*functions, ast.ClassDef)):
            result[item.name] = ast.dump(item)
            if isinstance(item, ast.ClassDef):
                for method in item.body:
                    if isinstance(method, functions):
                        result[item.name + "." + method.name] = ast.dump(method)
    return result


def review(db, seed, before, proposed, package=None, *, focused=False):
    old, new = declarations(before), declarations(proposed)
    changed = sorted(name for name in old if old[name] != new.get(name))
    files = set()
    for symbol in changed:
        response = graph.run(db, "python_impact", path=seed, symbol=symbol)
        if response["truncated"]:
            raise ValueError(f"Incomplete impact for {symbol}")
        if focused:
            files.update(response["referencing_files"])
            files.update(response["dependency_files"])
        else:
            files.update(response["files"])
    return changed, {path for path in files if path.startswith((package or seed.rpartition("/")[0]) + "/")}


def replay(project, number, seed, base, merge, *, package=None, focused=False):
    package = package or seed.rpartition("/")[0]
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        repo = Path(tmp)
        git_sources.git(repo, "init", "-q")
        fetch(repo, project, base)
        git_sources.git(repo, "update-ref", "HEAD", base)
        stats = engine.index(db, repo, True)
        predicted = predict(db, seed, package)
        fetch(repo, project, merge)
        header = git_sources.git(repo, "cat-file", "commit", merge).splitlines()
        if header[1] != ("parent " + base).encode():
            raise ValueError("Unexpected first parent")
        # Separate review-time experiment. Only the seed patch is supplied,
        # and all impact queries still run on the original database.
        symbols, candidates = review(
            db,
            seed,
            git_sources.git(repo, "show", f"{base}:{seed}"),
            git_sources.git(repo, "show", f"{merge}:{seed}"),
            package,
            focused=focused,
        )
        changed = (
            git_sources.git(
                repo,
                "diff",
                "--no-ext-diff",
                "--no-renames",
                "--name-only",
                "-z",
                base,
                merge,
                "--",
                package,
            )
            .decode()
            .split("\0")
        )
        actual = {path for path in changed if path.endswith(".py")}
        return {
            "project": project,
            "pr": number,
            "errors": stats["errors"],
            "seed_changed": seed in actual,
            "predicted": sorted(predicted),
            "actual": sorted(actual - {seed}),
            "hits": sorted(predicted & actual),
            "seed_review": {
                "symbols": symbols,
                "predicted": sorted(candidates),
                "hits": sorted(candidates & actual),
            },
        }


def run(root, history=False, download=False):
    result = {}
    for name, spec in LABELS.items():
        repo = root / name
        if download and not repo.exists():
            repo.mkdir(parents=True)
            git_sources.git(repo, "init", "-q")
            fetch(repo, name, spec["revision"])
            git_sources.git(repo, "update-ref", "HEAD", spec["revision"])
        if not (repo / ".git").exists() or git_sources.revision(repo) != spec["revision"]:
            raise ValueError(f"Expected {name} at {spec['revision']}")
        with closing(sqlite3.connect(":memory:")) as db:
            stats = engine.index(db, repo, True)
            result[name] = dict(errors=stats["errors"], **score(db, spec["sites"]))
    if history:
        result["history"] = [replay(*args) for args in HISTORY]
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--fetch", action="store_true", help="Create missing pinned repositories from GitHub")
    parser.add_argument(
        "--history", action="store_true", help="Fetch pinned parent and merge commits from GitHub"
    )
    args = parser.parse_args()
    print(json.dumps(run(args.root, args.history, args.fetch), indent=2))
