"""Offline fictional capability benchmark. Run with the local semantic extras."""

import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from depvoyage import engine, graph, semantic

# Only the catalog is indexed. Requests and judgments stay outside the fixture.
CATALOG = {
    "travel": (
        "flight reservation changes", "lost baggage tracing", "airport lounge admission",
        "frequent flyer mileage transfer", "ticket refund", "seat selection",
        "boarding pass reissue", "special meal booking", "excess baggage payment",
        "wheelchair assistance",
    ),
    "payroll": (
        "direct deposit enrollment", "overtime compensation", "tax withholding adjustment",
        "payslip download", "salary advance", "expense reimbursement",
        "annual leave balance", "pension contribution changes", "bonus payment",
        "bank account replacement",
    ),
}

REQUESTS = (
    ("Can I fly home a day later?", "flight reservation changes"),
    ("My suitcase never arrived at the carousel.", "lost baggage tracing"),
    ("Can I give my air miles to my sister?", "frequent flyer mileage transfer"),
    ("I'd like an aisle next to my partner.", "seat selection"),
    ("Please serve me vegan food on board.", "special meal booking"),
    ("I need help getting to the plane because I cannot walk.", "wheelchair assistance"),
    ("Pay me for the extra hours I worked on Sunday.", "overtime compensation"),
    ("Where can I print last month's earnings statement?", "payslip download"),
    ("Can I get part of my wages before payday?", "salary advance"),
    ("I paid for the client dinner myself. How do I claim it back?", "expense reimbursement"),
    ("How many vacation days do I have left?", "annual leave balance"),
    ("Send my next paycheck to a different bank.", "bank account replacement"),
    ("Please renew our office printer lease.", None),
    ("Can you reset my email password?", None),
    ("I want to buy travel insurance.", None),
    ("How do I apply for a job at the airline?", None),
)


def evaluate(db, folder):
    path = f"{folder}/facts.depvoyage.jsonl"
    visible = {f"capability:{name}": line for line, name in enumerate(CATALOG[folder], 1)}
    graph.restrict(db, [folder])
    rows = []
    for intent, target in REQUESTS:
        kind = "unsupported" if target is None else "positive" if target in CATALOG[folder] else "hidden"
        expected = f"capability:{target}" if kind == "positive" else None
        matches = graph.run(db, "discover", intent=intent)["matches"]
        nodes = [hit["node"] for hit in matches]
        if len(nodes) > 5 or len(set(nodes)) != len(nodes):
            raise ValueError("Expected up to five distinct candidates")
        for hit in matches:
            node = hit["node"]
            if node not in visible or hit["path"] != path or hit["line"] != visible[node]:
                raise ValueError("Out-of-scope candidate or incorrect citation")
            graph.get_evidence(db, path, hit["line"], hit["digest"])
        rows.append(dict(folder=folder, intent=intent, kind=kind, expected=expected,
                         rank=nodes.index(expected) + 1 if expected in nodes else None,
                         candidates=[(hit["node"], hit["score"]) for hit in matches]))
    return rows


def summarize(rows):
    positives = [row for row in rows if row["kind"] == "positive"]
    summary = dict(positives=len(positives), top1=sum(r["rank"] == 1 for r in positives),
                   top5=sum(r["rank"] is not None for r in positives))
    for kind in ("hidden", "unsupported"):
        negatives = [row for row in rows if row["kind"] == kind]
        summary[kind] = dict(total=len(negatives), empty=sum(not r["candidates"] for r in negatives))
    return summary


def run():
    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        for folder, names in CATALOG.items():
            (root / folder).mkdir()
            (root / folder / "facts.depvoyage.jsonl").write_text("".join(
                json.dumps(dict(source=f"capability:{name}", relation="implements",
                                target=f"system:{folder}")) + "\n" for name in names
            ))
        rows = []
        with closing(sqlite3.connect(":memory:")) as index:
            engine.index(index, root, embeddings=True)
            for folder in CATALOG:
                with closing(sqlite3.connect(":memory:")) as db:
                    index.backup(db)
                    rows.extend(evaluate(db, folder))
        return dict(model=semantic.MODEL, revision=semantic.REVISION, summary=summarize(rows), rows=rows)


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
