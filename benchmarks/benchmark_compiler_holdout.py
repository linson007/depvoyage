"""Score direct compiler edges on three pinned, source-only Git repositories."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, git_sources

LABELS = json.loads(Path(__file__).with_name("compiler_holdout.json").read_text())
LANGUAGES = {"java_modules": "java", "go": "go", "typescript": "ts"}


def score(db, name, spec):
    language = LANGUAGES[spec["flag"]]
    prefix = name + "/" + spec["base"]
    misses, distractors = [], []
    for source, line, expected, wrong in spec["sites"]:
        site = f"{source}:{line}"
        rows = db.execute(
            "SELECT dst FROM edges WHERE path=? AND line=? AND rel=?",
            (prefix + source, line, language + "_calls"),
        )
        found = {node.partition(":")[2] for (node,) in rows}
        if prefix + expected not in found:
            misses.append({"site": site, "targets": sorted(found)})
        if prefix + wrong in found:
            distractors.append(site)
    total = len(spec["sites"])
    return {"sites": total, "hits": total - len(misses), "misses": misses, "distractor_hits": distractors}


def measure(root, name, spec, download):
    repo = root / name
    if download and not repo.exists():
        repo.mkdir(parents=True)
        git_sources.git(repo, "init", "-q")
        git_sources.git(
            repo,
            "fetch",
            "-q",
            "--no-tags",
            "--depth=1",
            f"https://github.com/{spec['repo']}.git",
            spec["revision"],
        )
        git_sources.git(repo, "update-ref", "HEAD", spec["revision"])
    if not (repo / ".git").exists() or git_sources.revision(repo) != spec["revision"]:
        raise ValueError(f"Wrong or missing HEAD for {name}")
    # Isolate one repository without moving or modifying the user's worktree.
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        folder = Path(tmp)
        target = folder / name
        git_sources.git(
            folder, "clone", "-q", "--no-local", "--no-checkout", "--depth=1", str(repo.resolve()), name
        )
        if git_sources.revision(target) != spec["revision"]:
            raise ValueError(f"Snapshot changed for {name}")
        flags = {spec["flag"]: True}
        cold = engine.index(db, folder, True, **flags)
        warm = engine.index(db, folder, True, **flags)
        if warm["reindexed"] or warm["removed"]:
            raise ValueError("Unexpected changes")
        return {
            "revision": spec["revision"],
            "files": cold["reindexed"],
            "errors": cold["errors"],
            **score(db, name, spec),
        }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    print(json.dumps({n: measure(args.root, n, s, args.fetch) for n, s in LABELS.items()}, indent=2))
