"""Offline dependency discovery. Source files are parsed, never imported."""

import argparse
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from importlib.util import find_spec
from pathlib import Path

import git_sources
import graph
import semantic
import ts_analysis
from extractors import extract, supported

RUNTIME = "@runtime/observations.depvoyage.jsonl"
SKIP = {
    "@runtime",
    ".depvoyage",
    ".agents",
    ".codex",
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    "venv",
    "build",
    "dist",
}


def sources(root):
    def fail(error):
        raise error

    for directory, dirs, names in os.walk(root, onerror=fail):
        dirs[:] = sorted(set(dirs) - SKIP)
        for name in sorted(names):
            if supported(name):
                yield Path(directory) / name


def index(db, root, git_mode=False, *, runtime_update=None, typescript=False, embeddings=False):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS bindings(path TEXT, symbol TEXT, role TEXT, node TEXT, line INTEGER);
        CREATE INDEX IF NOT EXISTS binding_file ON bindings(path);
        CREATE INDEX IF NOT EXISTS binding_symbol ON bindings(symbol,role);
        CREATE INDEX IF NOT EXISTS binding_node ON bindings(node,role);
        CREATE TABLE IF NOT EXISTS concepts(path TEXT,node TEXT,label TEXT,line INTEGER,vector BLOB,
                                           PRIMARY KEY(path,node));
        CREATE INDEX IF NOT EXISTS pending ON concepts(label) WHERE vector IS NULL;
        CREATE TABLE IF NOT EXISTS regions(path TEXT,start INTEGER,end INTEGER,kind TEXT,name TEXT);
        CREATE INDEX IF NOT EXISTS region_lookup ON regions(path,start,end);
        CREATE TABLE IF NOT EXISTS metadata(key TEXT PRIMARY KEY, value TEXT);
        CREATE TABLE IF NOT EXISTS revisions(prefix TEXT PRIMARY KEY, head TEXT);
        CREATE TABLE IF NOT EXISTS excerpts(path TEXT, line INTEGER, body TEXT, PRIMARY KEY(path,line));
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, digest TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS edges(path TEXT, src TEXT, rel TEXT, dst TEXT, line INTEGER);
        CREATE INDEX IF NOT EXISTS outgoing ON edges(src);
        CREATE INDEX IF NOT EXISTS incoming ON edges(dst);
        CREATE INDEX IF NOT EXISTS origin ON edges(path);
        CREATE TABLE IF NOT EXISTS words(path TEXT, term TEXT, node TEXT, PRIMARY KEY(path,term,node));
        CREATE INDEX IF NOT EXISTS errors ON files(error) WHERE error IS NOT NULL;
        CREATE INDEX IF NOT EXISTS lookup ON words(term,node);
    """)
    root = root.resolve()
    if not root.is_dir():
        raise ValueError("Expected a directory containing repositories")
    with db:
        db.execute("BEGIN IMMEDIATE")
        parsers = ("yaml", "tree_sitter", "tree_sitter_java", "tree_sitter_go", "tree_sitter_typescript")
        version = "8:" + "".join(str(int(find_spec(mod) is not None)) for mod in parsers)
        if typescript:
            if not find_spec("tree_sitter") or not find_spec("tree_sitter_typescript"):
                raise ValueError("Install requirements-languages.txt for --typescript")
            version += ":ts1"
        if db.execute("SELECT value FROM metadata WHERE key='extractors'").fetchone() != (version,):
            for table in (
                "revisions",
                "edges",
                "files",
                "words",
                "excerpts",
                "regions",
                "concepts",
                "bindings",
            ):
                db.execute(f"DELETE FROM {table}")
            db.execute("INSERT OR REPLACE INTO metadata VALUES('extractors',?)", (version,))
        if git_mode:
            changed, removed = refresh_git(db, root, typescript)
            if runtime_update:
                runtime_update()
            else:
                clear(db, RUNTIME)
        else:
            db.execute("DELETE FROM revisions")
            changed, removed = refresh_files(db, root, typescript)
        model_key = semantic.REVISION if embeddings else "disabled"
        if db.execute("SELECT value FROM metadata WHERE key='model'").fetchone() != (model_key,):
            db.execute("UPDATE concepts SET vector=NULL WHERE vector IS NOT NULL")
            db.execute("INSERT OR REPLACE INTO metadata VALUES('model',?)", (model_key,))
        if embeddings:
            semantic.build(db)
        errors = db.execute("SELECT path,error FROM files WHERE error IS NOT NULL").fetchall()
    return {"reindexed": changed, "removed": removed, "errors": errors}


def refresh_files(db, root, typescript):
    old = dict(db.execute("SELECT path,digest FROM files"))
    changed = 0
    ts_units = {}
    dirty = set()
    for file in sources(root):
        path = str(file.relative_to(root))
        if not file.is_file() or file.is_symlink() or root not in file.resolve().parents:
            continue
        data = file.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        modified = old.pop(path, None) != digest
        if typescript and path.endswith(".ts"):
            unit = ts_analysis.unit(path)
            ts_units.setdefault(unit, {})[path] = data
            if modified:
                dirty.add(unit)
        elif modified:
            store_file(db, path, data, digest)
            changed += 1
    for path in old:
        if typescript and path.endswith(".ts"):
            dirty.add(ts_analysis.unit(path))
        clear(db, path)
    for unit in sorted(dirty):
        changed += store_typescript(db, ts_units.get(unit, {}))
    return changed, len(old)


def refresh_git(db, root, typescript):
    repos = git_sources.repositories(root, SKIP)
    revisions = dict(db.execute("SELECT prefix,head FROM revisions"))
    # A filesystem index or a switch between single and multiple checkouts
    # has a different path namespace. Reconcile all paths in that case.
    reset = not revisions or ("" in revisions) != ("" in repos)
    stale = set()
    if reset or revisions.keys() - repos.keys():
        stale = {
            path
            for (path,) in db.execute("SELECT path FROM files")
            if reset or path.partition("/")[0] + "/" not in repos
        }
    changed = removed = 0
    db.execute("DELETE FROM revisions")
    for prefix, repo in repos.items():
        head = git_sources.git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        previous = None if reset else revisions.get(prefix)
        db.execute("INSERT INTO revisions VALUES(?,?)", (prefix, head))
        if head == previous:
            continue
        if (
            previous
            and subprocess.run(
                ["git", "-C", str(repo), "cat-file", "-e", previous], check=False, stderr=subprocess.DEVNULL
            ).returncode
        ):
            previous = None
            stale.update(path for (path,) in db.execute("SELECT path FROM files") if path.startswith(prefix))
        entries = git_sources.changes(repo, previous, head, SKIP)
        if typescript:
            entries = list(entries)
            dirty = {ts_analysis.unit(prefix + name) for name, _ in entries if name.endswith(".ts")}
            # A deletion can invalidate facts whose evidence lives in an unchanged caller.
            if dirty:
                snapshot = git_sources.changes(repo, None, head, SKIP) if previous else entries
                selected = [
                    (name, oid)
                    for name, oid in snapshot
                    if name.endswith(".ts") and oid and ts_analysis.unit(prefix + name) in dirty
                ]
                units = {}
                for name, data in git_sources.blobs(repo, selected):
                    path = prefix + name
                    stale.discard(path)
                    units.setdefault(ts_analysis.unit(path), {})[path] = data
                for files in units.values():
                    changed += store_typescript(db, files)
                entries = [(name, oid) for name, oid in entries if not name.endswith(".ts") or not oid]
        for name, data in git_sources.blobs(repo, entries):
            path = prefix + name
            stale.discard(path)
            if data is None:
                if db.execute("SELECT 1 FROM files WHERE path=?", (path,)).fetchone():
                    clear(db, path)
                    removed += 1
            else:
                store_file(db, path, data, hashlib.sha256(data).hexdigest())
                changed += 1
    for path in stale:
        clear(db, path)
    return changed, removed + len(stale)


def store_typescript(db, files):
    facts = ts_analysis.compile_files(files)
    for path, data in files.items():
        store_file(db, path, data, hashlib.sha256(data).hexdigest(), facts.get(path, []))
    return len(files)


def store_file(db, path, data, digest, extra=()):
    clear(db, path)
    error = None
    try:
        source = data.decode().replace("\r\n", "\n").replace("\r", "\n")
        regions = []
        ports = []
        edges = extract(path, source, regions, ports)
        edges.extend(extra)
        if edges or ports:
            db.executemany("INSERT INTO regions VALUES(?,?,?,?,?)", ((path, *r) for r in regions))
    except (ValueError, SyntaxError, RecursionError, ImportError) as exc:
        edges, ports, error = [], [], type(exc).__name__
    db.execute("INSERT INTO files VALUES(?,?,?)", (path, digest, error))
    lines = source.split("\n") if edges or ports else []
    for symbol, role, node, line in ports:
        db.execute("INSERT INTO bindings VALUES(?,?,?,?,?)", (path, symbol, role, node, line))
        db.execute("INSERT OR IGNORE INTO excerpts VALUES(?,?,?)", (path, line, lines[line - 1][:400]))
        if role == "py_calls":
            db.executemany(
                "INSERT OR IGNORE INTO words VALUES(?,?,?)", ((path, t, node) for t in graph.terms(node))
            )
    for src, rel, dst, line in edges:
        db.execute("INSERT OR IGNORE INTO excerpts VALUES(?,?,?)", (path, line, lines[line - 1][:400]))
        db.execute("INSERT INTO edges VALUES(?,?,?,?,?)", (path, src, rel, dst, line))
        semantic.record(db, path, src, rel, dst, line)
        for node in (src, dst):
            db.executemany(
                "INSERT OR IGNORE INTO words VALUES(?,?,?)", ((path, t, node) for t in graph.terms(node))
            )


def clear(db, path):
    for table in ("words", "edges", "files", "excerpts", "regions", "concepts", "bindings"):
        db.execute(f"DELETE FROM {table} WHERE path=?", (path,))


def query(db, intent, depth=4):
    return graph.run(db, "analyze_impact", intent=intent, depth=depth)


def dispatch(db, request):
    if (
        not isinstance(request, dict)
        or request.get("jsonrpc") != "2.0"
        or not isinstance(request.get("method"), str)
    ):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in request:
        return
    reply = {"jsonrpc": "2.0", "id": request["id"]}
    method, params = request["method"], request.get("params", {})
    if method == "initialize":
        reply["result"] = {
            "protocolVersion": "2025-06-18",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "depvoyage", "version": "0.2.0"},
        }
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": graph.TOOLS}
    elif method == "tools/call":
        if not isinstance(params, dict) or params.get("name") not in [t["name"] for t in graph.TOOLS]:
            reply["error"] = {"code": -32602, "message": "Unknown tool"}
        else:
            try:
                arguments = params.get("arguments")
                if not isinstance(arguments, dict):
                    raise TypeError("Expected an argument object")
                output = graph.run(db, params["name"], **arguments)
                reply["result"] = {"content": [{"type": "text", "text": json.dumps(output)}]}
            except (ValueError, TypeError) as exc:
                reply["result"] = {
                    "isError": True,
                    "content": [{"type": "text", "text": str(exc) or "Invalid arguments"}],
                }
    else:
        reply["error"] = {"code": -32601, "message": "Unknown method"}
    return reply


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("dependencies.sqlite"))
    parser.add_argument(
        "--allow", action="append", help="Restrict reads to a top-level directory (repeatable)"
    )
    actions = parser.add_subparsers(required=True, dest="action")
    indexing = actions.add_parser("index")
    indexing.add_argument("root", type=Path)
    indexing.add_argument("--semantic", action="store_true", help="Embed local capability labels")
    indexing.add_argument(
        "--typescript", action="store_true", help="Resolve calls with the TypeScript compiler"
    )
    indexing.add_argument("--git", action="store_true", help="Index committed HEAD snapshots only")
    for tool in graph.TOOLS:
        action = actions.add_parser(
            "query" if tool["name"] == "analyze_impact" else tool["name"], help=tool["description"]
        )
        schema = tool["inputSchema"]
        for key, spec in schema["properties"].items():
            flag = key if key in schema["required"] else "--" + key
            action.add_argument(
                flag,
                type=int if spec["type"] == "integer" else str,
                default=argparse.SUPPRESS,
                choices=spec.get("enum"),
            )
    actions.add_parser("serve")
    args = parser.parse_args()
    if args.action == "index":
        if args.allow:
            parser.error("--allow only applies to queries and serve")
        if not args.root.is_dir():
            parser.error("Expected an existing root directory")
        if not args.db.exists():
            args.db.touch(mode=0o600, exist_ok=False)
        with sqlite3.connect(args.db) as db:
            result = index(
                db, args.root.resolve(), args.git, typescript=args.typescript, embeddings=args.semantic
            )
    else:
        if not args.db.is_file():
            parser.error("Database missing. Run index first.")
        db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        if not db.execute("SELECT 1 FROM sqlite_master WHERE name='bindings'").fetchone():
            parser.error("Index format is outdated. Run index again.")
        graph.restrict(db, args.allow)
        if args.action == "serve":
            for line in sys.stdin:
                try:
                    reply = dispatch(db, json.loads(line))
                except json.JSONDecodeError:
                    reply = {
                        "jsonrpc": "2.0",
                        "id": None,
                        "error": {"code": -32700, "message": "Parse error"},
                    }
                if reply:
                    print(json.dumps(reply), flush=True)
            return
        kwargs = vars(args).copy()
        del kwargs["db"], kwargs["action"], kwargs["allow"]
        try:
            result = graph.run(db, "analyze_impact" if args.action == "query" else args.action, **kwargs)
        except ValueError as exc:
            parser.error(str(exc))
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
