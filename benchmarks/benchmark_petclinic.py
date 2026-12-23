"""Evaluate direct Angular-to-Spring calls at two pinned public Git revisions."""

import argparse
import json
import sqlite3
import subprocess
import tempfile
from pathlib import Path
from statistics import median
from time import perf_counter

from depvoyage import engine, graph

CLIENT = "spring-petclinic-angular"
SERVER = "spring-petclinic-rest"
REVISIONS = {
    CLIENT: "eefa436ea781674773cbf3496fe345dd075f382d",
    SERVER: "476026ae8bc519b197bc70d55f936b3c6449972d",
}


def expectations():
    """Pairs reviewed against client calls, operation IDs and v1 controller signatures."""
    result = {}
    for model, plural in (
        ("Owner", "Owners"),
        ("Pet", "Pets"),
        ("PetType", "PetTypes"),
        ("Vet", "Vets"),
        ("Visit", "Visits"),
        ("Specialty", "Specialties"),
    ):
        prefix = f"typescript:{CLIENT}/src/app/{plural.lower()}/{model.lower()}.service.ts.{model}Service."
        methods = {
            "get" + plural: "list" + plural,
            "get" + model + "ById": "get" + model,
            "update" + model: "update" + model,
            "delete" + model: "delete" + model,
            "add" + model: "add" + model,
        }
        if model == "Owner":
            methods["searchOwners"] = "listOwners"
        for caller, operation in methods.items():
            controller = model
            if operation in ("addPet", "addVisit"):
                operation += "ToOwner"
                controller = "Owner"
            name = controller + "RestControllerV1"
            result[prefix + caller] = (
                f"java:{SERVER}/src/main/java/org/springframework/samples/petclinic/rest/controller/v1/"
                f"{name}.java.{name}.{operation}"
            )
    return result


def prepare(root, revisions=REVISIONS):
    for name, sha in revisions.items():
        repo = root / name
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True)
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "fetch",
                "-q",
                "--no-tags",
                "--depth=1",
                f"https://github.com/spring-petclinic/{name}.git",
                sha,
            ],
            check=True,
        )
        # Only committed objects are needed. Never run or check out the applications.
        subprocess.run(["git", "-C", str(repo), "update-ref", "HEAD", sha], check=True)


def measure(root):
    if {f.name for f in root.iterdir() if (f / ".git").exists()} != set(REVISIONS):
        raise ValueError("Use a dedicated root containing the two pinned repositories")
    db = sqlite3.connect(":memory:")
    try:
        times = {}
        for key in ("cold_ms", "unchanged_ms"):
            start = perf_counter()
            result = engine.index(db, root, True, typescript=True)
            times[key] = round(1000 * (perf_counter() - start), 2)
            if result["errors"]:
                raise ValueError(result["errors"])
        if result["reindexed"] or result["removed"]:
            raise ValueError("Expected a stable snapshot")
        revisions = {prefix.rstrip("/"): sha for prefix, sha in db.execute("SELECT * FROM revisions")}
        if revisions != REVISIONS:
            raise ValueError("Unexpected revisions")
        expected = set(expectations().items())
        actual = set()
        timings = []
        for caller in sorted(dict(expected)):
            start = perf_counter()
            result = graph.run(db, "expand_node", node=caller, direction="forward", depth=3)
            timings.append((perf_counter() - start) * 1000)
            actual.update(
                (caller, f["target"]) for f in result["evidence"] if f["relation"] == "implemented_by"
            )
        hits = len(expected & actual)
        return {
            **times,
            "revisions": revisions,
            "files": db.execute("SELECT count(*) FROM files").fetchone()[0],
            "median_query_ms": round(median(timings), 3),
            "hits": hits,
            "expected": len(expected),
            "precision": round(hits / max(1, len(actual)), 4),
            "recall": round(hits / len(expected), 4),
            "unexpected": sorted(actual - expected),
            "missing": sorted(expected - actual),
        }
    finally:
        db.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group(required=True)
    options.add_argument("--root", type=Path)
    options.add_argument("--fetch", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp) if args.fetch else args.root
        if args.fetch:
            prepare(root)
        report = measure(root)
        print(json.dumps(report, indent=2))
        if report["missing"] or report["unexpected"]:
            raise SystemExit(1)
