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


def call_table(db):
    db.execute("""CREATE TABLE IF NOT EXISTS scip_calls(
        prefix TEXT, head TEXT, path TEXT, line INTEGER, caller TEXT, callee TEXT,
        PRIMARY KEY(path,line,caller,callee))""")
    db.execute("CREATE INDEX IF NOT EXISTS scip_in ON scip_calls(callee)")
    db.execute("CREATE INDEX IF NOT EXISTS scip_out ON scip_calls(caller)")
    db.execute("""CREATE TRIGGER IF NOT EXISTS discard_scip_calls AFTER DELETE ON occurrences
                  BEGIN DELETE FROM scip_calls WHERE path=OLD.path; END""")


def link_calls(db, prefix, commit, path):
    """Join exact SCIP coordinates to Java syntax without interpreting references as calls."""
    from depvoyage import context, languages

    if not path.endswith(".java") or not context.active(db):
        return
    try:
        parser = languages.parser("java")
    except ImportError:
        return
    source = "\n".join(
        body
        for (body,) in db.execute(
            """SELECT body FROM chunks JOIN code_search ON code_search.rowid=id
        WHERE path=? ORDER BY start""",
            (path,),
        )
    )
    if not source:
        return
    call_table(db)
    db.execute("DELETE FROM scip_calls WHERE path=?", (path,))
    root = parser.parse(source.encode()).root_node
    if root.has_error:
        return
    positions = {}
    for line, col, symbol, role in db.execute(
        """SELECT line,col,symbol,role FROM occurrences WHERE path=? AND prefix=? AND head=?
           AND role IN ('definition','reference')""",
        (path, prefix, commit),
    ):
        positions.setdefault((line - 1, col, role), set()).add(symbol)
    lines = source.split("\n")

    def symbol(node, role):
        name = node.child_by_field_name("name")
        if name:
            row, col = name.start_point
            # Avoid guessing the producer's character encoding after non-ASCII text.
            if lines[row][:col].isascii():
                matches = positions.get((row, col, role), set())
                if len(matches) == 1:
                    return next(iter(matches))
        return None

    stack = [(root, None)]
    while stack:
        node, caller = stack.pop()
        if node.type in ("method_declaration", "constructor_declaration"):
            caller = symbol(node, "definition")
        elif node.type in ("class_body", "lambda_expression", "interface_body", "enum_body"):
            caller = None
        elif caller and node.type == "method_invocation":
            callee = symbol(node, "reference")
            if callee:
                line = node.child_by_field_name("name").start_point[0] + 1
                db.execute(
                    "INSERT OR IGNORE INTO scip_calls VALUES(?,?,?,?,?,?)",
                    (prefix, commit, path, line, caller, callee),
                )
        stack.extend((child, caller) for child in node.named_children)


def symbol_key(symbol):
    """Drop the version, so a consumer on an older release still matches the provider."""
    fields = symbol.split(" ", 4)
    if len(fields) != 5 or "." in fields[1:3] or fields[2] in ("", "jdk") or not fields[4]:
        return None
    return f"symbol:{fields[1]} {fields[2]} {fields[4]}"


def link_symbols(db, prefix):
    """Join published symbols across repositories. Uses inside the defining repository stay local."""
    db.execute("""CREATE TRIGGER IF NOT EXISTS discard_symbol_links AFTER DELETE ON occurrences
                  BEGIN DELETE FROM edges WHERE path=OLD.path AND rel IN ('uses_symbol','defined_in'); END""")
    defined, used = {}, {}
    for path, line, symbol, role in db.execute(
        "SELECT path,line,symbol,role FROM occurrences WHERE prefix=? ORDER BY path,line", (prefix,)
    ):
        key = symbol_key(symbol)
        if key and role in ("definition", "reference"):
            (defined if role == "definition" else used).setdefault((key, path), line)
    db.execute(
        """DELETE FROM edges WHERE rel IN ('uses_symbol','defined_in')
           AND path IN (SELECT path FROM occurrences WHERE prefix=?)""",
        (prefix,),
    )
    own = {key for key, _ in defined}
    db.executemany(
        "INSERT INTO edges VALUES(?,?,?,?,?)",
        [
            *((path, key, "defined_in", "file:" + path, line) for (key, path), line in defined.items()),
            *(
                (path, "file:" + path, "uses_symbol", key, line)
                for (key, path), line in used.items()
                if key not in own
            ),
        ],
    )


def ingest(db, document, prefix, commit, *, replace=False):
    from depvoyage import change_evidence
    from depvoyage.engine import require_current_index

    require_current_index(db)
    with db:
        db.execute("BEGIN IMMEDIATE")
        if db.execute("SELECT value FROM metadata WHERE key='mode'").fetchone() == ("hub",):
            raise ValueError("Import compiler evidence before publishing")
        count = install(db, document, prefix, commit, replace=replace)
        # A manual merge no longer represents a complete cached artifact.
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scip_imports'").fetchone():
            db.execute("DELETE FROM scip_imports WHERE prefix=?", (prefix,))
        db.execute("INSERT OR REPLACE INTO metadata VALUES('generation',?)", (change_evidence.generation(),))
        return count


def install(db, document, prefix, commit, *, replace=False):
    """Import into the caller's index transaction. Never advance the revision separately."""
    if not db.in_transaction:
        raise ValueError("Expected an index transaction")
    if not isinstance(document, dict) or "documents" not in document:
        raise ValueError("Expected SCIP documents")
    if prefix and not re.fullmatch(r"[^/]+/", prefix):
        raise ValueError("Use a checkout prefix ending in /")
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
    for path in matched:
        link_calls(db, prefix, commit, path)
    link_symbols(db, prefix)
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
                "node": "scip:" + actual,
                "exact": actual == symbol,
            }
            for p, l, c, r, h, d, actual in rows[:limit]
        ],
        "truncated": len(rows) > limit,
    }


def neighbors(db, node):
    """Traverse exact, visible compiler occurrences. A reference need not be a call."""
    if node.startswith("scip-file:"):
        where, key = "path", node[10:]
    elif node.startswith("scip:"):
        where, key = "symbol", node[5:]
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scip_calls'").fetchone():
            for a, b, path, line, digest in db.execute(
                """SELECT caller,callee,path,line,digest FROM scip_calls
                   JOIN revisions USING(prefix,head) JOIN files USING(path)
                   WHERE caller=? OR callee=? ORDER BY path,line,caller,callee LIMIT 5001""",
                (key, key),
            ):
                yield "scip:" + a, "scip_calls", "scip:" + b, path, line, digest
    else:
        return
    for path, line, symbol, role, digest in db.execute(
        f"""SELECT DISTINCT path,line,symbol,role,digest FROM occurrences
            JOIN revisions USING(prefix,head) JOIN files USING(path) WHERE {where}=?
            ORDER BY path,line,symbol,role LIMIT 5001""",
        (key,),
    ):
        file, name = "scip-file:" + path, "scip:" + symbol
        if role == "reference":
            yield file, "scip_references", name, path, line, digest
        else:
            yield (
                name,
                "scip_implemented_by" if role == "implementation" else "scip_defined_in",
                file,
                path,
                line,
                digest,
            )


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
