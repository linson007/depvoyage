"""Replay one real API change. Prediction uses only the earlier source snapshots."""

import json
import sqlite3
import subprocess
import tempfile
from contextlib import closing
from pathlib import Path

from benchmarks.benchmark_petclinic import CLIENT, SERVER, prepare
from depvoyage import engine, graph

BEFORE = {
    CLIENT: "328115dc1b11422fc9a3543a4755d7e2385ffd3c",
    SERVER: "d35009035de3b6981d8aaaaf7ac4c0995e89ff91",
}
CHANGE = "5180cc9bd0163393c4e628bedc1bc4c27cfaab1b"
NODE = f"field:{SERVER}/src/main/resources/openapi.yml#VisitFields.date"
WRITER = f"typescript:{CLIENT}/src/app/visits/visit.service.ts.VisitService."
EXPECTED = {WRITER + "addVisit", WRITER + "updateVisit"}


def evaluate(db, root):
    result = engine.index(db, root, True, typescript=True)
    if result["errors"]:
        raise ValueError(result["errors"])
    impact = graph.run(db, "field_impact", node=NODE)
    return {
        "reindexed": result["reindexed"],
        "required": impact["listed_required"],
        "operations": impact["operations"],
        "callers": impact["callers"],
        "truncated": impact["truncated"],
    }


def main():
    with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(tmp)
        prepare(root, BEFORE)
        before = evaluate(db, root)
        # The changed revision becomes available only after the prediction.
        repo = root / SERVER
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "fetch",
                "-q",
                "--depth=1",
                "--no-tags",
                f"https://github.com/spring-petclinic/{SERVER}.git",
                CHANGE,
            ],
            check=True,
        )
        subprocess.run(["git", "-C", str(repo), "update-ref", "HEAD", CHANGE, BEFORE[SERVER]], check=True)
        after = evaluate(db, root)
        with closing(sqlite3.connect(":memory:")) as clean:
            fresh = evaluate(clean, root)
        same = all(after[key] == fresh[key] for key in after if key != "reindexed")
        print(
            json.dumps(
                {
                    "before": before,
                    "after": after,
                    "clean_parity": same,
                    "unexpected": sorted(set(before["callers"]) - EXPECTED),
                    "missing": sorted(EXPECTED - set(before["callers"])),
                },
                indent=2,
            )
        )
        if (
            not same
            or before["required"]
            or not after["required"]
            or any(r["truncated"] or set(r["callers"]) != EXPECTED for r in (before, after))
        ):
            raise SystemExit(1)


if __name__ == "__main__":
    main()
