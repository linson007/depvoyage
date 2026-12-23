"""Literal Maven coordinates and optional, revision-bound SCIP occurrences."""

import argparse
import json
import re
import sqlite3
from contextlib import closing
from pathlib import Path
from xml.parsers import expat

from depvoyage import scip


def maven(path, source):
    """Only project and direct compile/runtime dependencies. Never load a parent or resolve entities."""
    parser = expat.ParserCreate(namespace_separator=" ")
    stack = []
    dependencies = []
    project = {}

    def reject(*args):
        raise ValueError("Unexpected DTD in pom")

    def start(tag, attrs):
        stack.append(tag.split()[-1])
        if stack == ["project", "dependencies", "dependency"]:
            dependencies.append({})

    def data(value):
        if stack and stack[-1] in {"groupId", "artifactId", "version", "scope"}:
            if stack[:-1] == ["project", "dependencies", "dependency"]:
                row = dependencies[-1]
            elif stack[:-1] in (["project"], ["project", "parent"]):
                row = project
            else:
                return
            key = ".".join(stack[1:]) if row is project else stack[-1]
            row[key] = row.get(key, "") + value
            row.setdefault("line", parser.CurrentLineNumber)

    parser.StartDoctypeDeclHandler = reject
    parser.StartElementHandler = start
    parser.EndElementHandler = lambda _: stack.pop()
    parser.CharacterDataHandler = data
    try:
        parser.Parse(source, True)
    except expat.ExpatError as exc:
        raise ValueError("Malformed Maven POM") from exc
    for row in [project, *dependencies]:
        group = row.get("groupId", row.get("parent.groupId", "")).strip()
        artifact = row.get("artifactId", "").strip()
        version = row.get("version", row.get("parent.version", "")).strip()
        if row.get("scope", "compile").strip() not in ("compile", "runtime"):
            continue
        if not all(re.fullmatch(r"[\w.-]+", v) for v in (group, artifact)):
            continue
        package = f"maven:{group}:{artifact}"
        owner = "file:" + path
        if row is project:
            yield package, "provided_by", owner, row["line"]
        else:
            yield owner, "depends_on", package, row["line"]
        if re.fullmatch(r"[\w.-]+", version):
            yield (
                owner,
                "provides_version" if row is project else "requests_version",
                package + "@" + version,
                row["line"],
            )


def ingest(db, document, prefix, commit, *, replace=False):
    from depvoyage.engine import require_current_index

    require_current_index(db)
    if not isinstance(document, dict) or "documents" not in document:
        raise ValueError("Expected SCIP documents")
    if prefix and not re.fullmatch(r"[^/]+/", prefix):
        raise ValueError("Use a checkout prefix ending in /")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone():
            raise ValueError("Use an operator connection")
        if db.execute("SELECT head FROM revisions WHERE prefix=?", (prefix,)).fetchone() != (commit,):
            raise ValueError("SCIP export must match the indexed revision")
        if db.execute("SELECT 1 FROM metadata WHERE key='replica'").fetchone():
            raise ValueError("Use the original index")
        matched = set()
        count = 0
        for doc in document["documents"]:
            if not isinstance(doc, dict) or not isinstance(doc.get("relativePath"), str):
                raise ValueError("Expected a SCIP relativePath")
            path = prefix + doc["relativePath"]
            if not db.execute("SELECT 1 FROM files WHERE path=?", (path,)).fetchone():
                continue
            for row in scip.occurrences(doc):
                if replace and path not in matched:
                    db.execute("DELETE FROM occurrences WHERE prefix=? AND path=?", (prefix, path))
                matched.add(path)
                values = (prefix, commit, path, *row)
                count += db.execute(
                    """INSERT INTO occurrences SELECT ?,?,?,?,?,?,?
                    WHERE NOT EXISTS (SELECT 1 FROM occurrences WHERE prefix=? AND head=?
                    AND path=? AND line=? AND col=? AND symbol=? AND role=?)""",
                    values + values,
                ).rowcount
        if not matched:
            raise ValueError("No usable SCIP occurrences matched the indexed checkout")
        return count


def symbol_occurrences(db, symbol, limit=20, versions="exact"):
    where = "symbol=?"
    values = (symbol,)
    if versions == "all":
        fields = symbol.split(" ", 4)
        if len(fields) != 5 or fields[1] != "maven" or fields[2] == "." or not all(fields):
            raise ValueError("Expected a versioned Maven SCIP symbol")
        # Seek to this package in occurrence_ids. Skip exactly the version token.
        prefix = " ".join(fields[:3])
        where = """symbol>=? AND symbol<? AND
            instr(substr(symbol,?), ' ')>1 AND
            substr(symbol,?+instr(substr(symbol,?), ' '))=?"""
        start = len(prefix) + 2
        values = (prefix + " ", prefix + "!", start, start, start, fields[4])
    rows = db.execute(
        f"""SELECT path,line,col,role,head,digest,symbol FROM occurrences
        JOIN revisions USING(prefix,head) JOIN files USING(path) WHERE {where}
        ORDER BY role,path,line,col,symbol LIMIT ?""",
        (*values, limit + 1),
    ).fetchall()
    return {
        "matches": [
            {
                "path": p,
                "line": l,
                "column_zero_based": c,
                "role": r,
                "commit": h,
                "digest": d,
                "symbol": actual,
                "exact": actual == symbol,
            }
            for p, l, c, r, h, d, actual in rows[:limit]
        ],
        "truncated": len(rows) > limit,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", required=True, type=Path)
    parser.add_argument("--prefix", default="")
    parser.add_argument("--commit", required=True)
    parser.add_argument("--replace", action="store_true", help="Replace paths with usable occurrences")
    parser.add_argument("artifact", type=Path)
    args = parser.parse_args()
    try:
        with closing(sqlite3.connect(args.db.resolve(strict=True).as_uri() + "?mode=rw", uri=True)) as db:
            print(
                json.dumps(
                    {
                        "occurrences": ingest(
                            db, scip.read(args.artifact), args.prefix, args.commit, replace=args.replace
                        )
                    }
                )
            )
    except (OSError, ValueError, TypeError, KeyError, AttributeError, sqlite3.Error, RecursionError) as exc:
        parser.error(f"Cannot load SCIP artifact ({type(exc).__name__}). Check the export, paths and commit.")
