"""Publish a read-only replica from trusted, disjoint Git index shards."""

import argparse
import json
import os
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import change_evidence, context, engine, java_context

TABLES = (
    "revisions",
    "changes_at_head",
    "occurrences",
    "spring_specs",
    "files",
    "excerpts",
    "edges",
    "bindings",
    "words",
    "regions",
    "flows",
    "incidents",
    "concepts",
    "call_gaps",
    "history",
)
MARKER = "depvoyage-replica-v1"


def reader(path):
    return sqlite3.connect(path.resolve(strict=True).as_uri() + "?mode=ro", uri=True)


class Quarantined(ValueError):
    """One shard cannot join this replica. Others can continue."""


def inspect(db):
    """Validate a shard before copying anything from it."""
    engine.require_current_index(db)
    metadata = dict(db.execute("SELECT key,value FROM metadata"))
    roots = {p for (p,) in db.execute("SELECT prefix FROM revisions")}
    if not roots or "" in roots or metadata.get("mode") != "git" or "replica" in metadata:
        raise Quarantined("Expected a multi-checkout Git index")
    searchable = metadata.pop("source_search", "0") == "1"
    metadata.pop("generation", None)
    stamp = metadata.pop("refreshed_at")
    metadata["extractors"] = metadata["extractors"].replace(":code", "")
    return roots, metadata, searchable, stamp


def copy(out, db, roots, searchable):
    """Copy selected checkouts. Leave host-local telemetry and provider links behind."""
    db.execute("CREATE TEMP TABLE IF NOT EXISTS selected(prefix TEXT PRIMARY KEY)")
    db.execute("DELETE FROM selected")
    db.executemany("INSERT INTO selected VALUES(?)", ((p,) for p in roots))
    for table in TABLES:
        column = "prefix" if table in ("revisions", "occurrences", "changes_at_head") else None
        where = f"{column}" if column else "substr(path,1,instr(path,'/'))"
        rows = db.execute(f"SELECT * FROM {table} WHERE {where} IN (SELECT prefix FROM selected)")
        params = ",".join("?" for _ in rows.description)
        out.executemany(f"INSERT INTO {table} VALUES({params})", rows)
    if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='scip_calls'").fetchone():
        java_context.call_table(out)
        out.executemany(
            "INSERT INTO scip_calls VALUES(?,?,?,?,?,?)",
            db.execute("""SELECT prefix,head,path,line,caller,callee FROM scip_calls
                JOIN revisions USING(prefix,head) JOIN files USING(path)
                WHERE prefix IN (SELECT prefix FROM selected)"""),
        )
    if searchable:
        trigrams = context.trigrams(out)
        for path, start, vector, header, body in db.execute(
            """SELECT path,start,vector,header,body FROM chunks JOIN code_search ON code_search.rowid=id
               WHERE substr(path,1,instr(path,'/')) IN (SELECT prefix FROM selected)"""
        ):
            key = out.execute(
                "INSERT INTO chunks(path,start,vector) VALUES(?,?,?)", (path, start, vector)
            ).lastrowid
            out.execute("INSERT INTO code_search(rowid,header,body) VALUES(?,?,?)", (key, header, body))
            if trigrams:
                out.execute("INSERT INTO code_trigrams(rowid,header,body) VALUES(?,?,?)", (key, header, body))


def omitted(db):
    result = {}
    count = db.execute("SELECT count(*) FROM files WHERE path LIKE '@%/%'").fetchone()[0]
    if count:
        result["generated_files"] = count
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='provider_links'").fetchone():
        if count := db.execute("SELECT count(*) FROM provider_links").fetchone()[0]:
            result["provider_links"] = count
    return result


def merge(out, shards, previous=None, strict=False, report=None):
    """Merge compatible shards. Retain the last good copy of a rejected shard."""
    report = {} if report is None else report
    report.update(quarantined=[], carried_forward=[], omitted={}, parse_errors={})
    accepted = []
    expected = None
    prefixes = set()
    history = {}
    saved = {}
    if previous is not None:
        saved = json.loads(
            (previous.execute("SELECT value FROM metadata WHERE key='shards'").fetchone() or ("{}",))[0]
        )
    names = [path.name for path in shards]
    if len(set(names)) != len(names):
        raise ValueError("Shard file names must be unique")
    for path in shards:
        try:
            with closing(reader(path)) as db:
                db.execute("BEGIN")
                roots, metadata, searchable, stamp = inspect(db)
                if expected is not None and expected != metadata:
                    raise Quarantined("Index settings differ from the first accepted shard")
                skipped = omitted(db)
        except (Quarantined, ValueError, OSError, sqlite3.Error, KeyError) as exc:
            if strict:
                raise ValueError(f"Shard {path.name} rejected: {exc}") from exc
            report["quarantined"].append({"shard": path.name, "reason": str(exc)[:200] or type(exc).__name__})
            continue
        # Two shards claiming one checkout is a configuration error, never a partial failure.
        if roots & prefixes:
            raise ValueError("Expected compatible, disjoint multi-checkout Git indexes")
        prefixes.update(roots)
        expected = metadata
        if skipped:
            report["omitted"][path.name] = skipped
        accepted.append((path, roots, searchable, stamp))
    if not accepted:
        raise ValueError("Provide at least one valid shard")
    searchable = all(row[2] for row in accepted)
    carried = []
    if previous is not None:
        old = dict(previous.execute("SELECT key,value FROM metadata"))
        compatible = old.get("extractors", "").replace(":code", "") == expected["extractors"]
        for row in report["quarantined"]:
            entry = saved.get(row["shard"])
            roots = set(entry["prefixes"]) - prefixes if entry and compatible else set()
            if roots:
                carried.append((row["shard"], roots, entry["refreshed_at"]))
                prefixes.update(roots)
                searchable = searchable and old.get("source_search") == "1"
                report["carried_forward"].append(
                    {"shard": row["shard"], "checkouts": sorted(roots), "refreshed_at": entry["refreshed_at"]}
                )
    context.configure(out, searchable)
    for path, roots, _, stamp in accepted:
        with closing(reader(path)) as db:
            db.execute("PRAGMA temp_store=MEMORY")
            db.execute("BEGIN")
            # The file may have changed after inspection.
            if inspect(db)[0] != roots:
                raise ValueError("A shard changed during publication. Retry.")
            copy(out, db, roots, searchable)
        history[path.name] = {"prefixes": sorted(roots), "refreshed_at": stamp}
    for name, roots, stamp in carried:
        copy(out, previous, roots, searchable)
        history[name] = {"prefixes": sorted(roots), "refreshed_at": stamp, "stale": True}
    for path, count in out.execute(
        "SELECT substr(path,1,instr(path,'/')),count(*) FROM files WHERE error IS NOT NULL GROUP BY 1"
    ):
        report["parse_errors"][path] = count
    for _, resolve in engine.RESOLVERS:
        resolve(out)
    out.execute("DELETE FROM metadata")
    out.executemany(
        "INSERT INTO metadata VALUES(?,?)",
        dict(
            expected,
            extractors=expected["extractors"] + (":code" if searchable else ""),
            source_search=str(int(searchable)),
            refreshed_at=min(entry["refreshed_at"] for entry in history.values()),
            generation=change_evidence.generation(),
            shards=json.dumps(history, sort_keys=True),
            replica=MARKER,
        ).items(),
    )
    report["checkouts"] = len(prefixes)
    report["source_search"] = searchable
    return len(prefixes)


def publish(output, shards, *, strict=False, report=None):
    if output.is_symlink() or output.resolve() in {p.resolve() for p in shards}:
        raise ValueError("Use a separate replica destination")
    if output.exists():
        with closing(reader(output)) as current:
            if current.execute("SELECT value FROM metadata WHERE key='replica'").fetchone() != (MARKER,):
                raise ValueError("Refusing to replace a non-replica")
    with TemporaryDirectory(dir=output.parent) as tmp:
        pending = Path(tmp) / "index"
        pending.touch(mode=0o600)
        with closing(sqlite3.connect(pending)) as db:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            engine.index(db, empty)
            with db:
                if output.exists():
                    with closing(reader(output)) as current:
                        current.execute("PRAGMA temp_store=MEMORY")
                        count = merge(db, shards, current, strict, report)
                else:
                    count = merge(db, shards, None, strict, report)
            if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                raise ValueError("Index integrity check failed")
        if any(Path(str(output) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")):
            raise ValueError("Destination must have no active writer or SQLite sidecars")
        with pending.open("rb") as stream:
            os.fsync(stream.fileno())
        pending.replace(output)
        directory = os.open(output.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)
    return count


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("shards", nargs="+", type=Path)
    parser.add_argument("--strict", action="store_true", help="Reject the whole publication on any bad shard")
    args = parser.parse_args()
    summary: dict = {}
    publish(args.output, args.shards, strict=args.strict, report=summary)
    print(json.dumps(summary, indent=2))
