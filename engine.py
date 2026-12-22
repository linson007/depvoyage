"""Offline dependency discovery. Source files are parsed, never imported."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import sys
import subprocess
import git_sources
from urllib.parse import urlsplit

SKIP = {".agents", ".codex", ".git", ".venv", "node_modules", "__pycache__", "venv", "build", "dist"}
VERBS = {"post", "put", "delete", "get", "patch"}


def terms(text):
    words = re.findall(r"[a-z0-9]+", re.sub("([a-z])([A-Z])", r"\1 \2", text).lower())
    return {"cancel" if w.startswith("cancel") else w.rstrip("s")
            for w in words if len(w) > 2 and w not in {"the", "for", "and", "with", "from", "after", "https"}}


def endpoint(value):
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname and not url.username:
            return "url:" + url._replace(query="", fragment="").geturl()
    except ValueError:
        pass


def literal(call, key):
    arg = next((k.value for k in call.keywords if k.arg == key), None)
    if arg is None and call.args:
        arg = call.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value


class Extract(ast.NodeVisitor):
    def __init__(self, path):
        self.scope = "python:" + path
        self.edges = []

    def visit_FunctionDef(self, node):
        previous = self.scope
        self.scope += "." + node.name
        self.generic_visit(node)
        self.scope = previous

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def visit_Call(self, node):
        self.generic_visit(node)
        if not isinstance(node.func, ast.Attribute):
            return
        method = node.func.attr
        owner = ast.unparse(node.func.value)
        target = relation = None
        if method in {"publish", "subscriber", "subscribe"}:
            value = literal(node, "topic")
            # publish(message, topic=...) or publish(topic, message)
            if method == "publish" and len(node.args) < 2 and not any(k.arg == "topic" for k in node.keywords):
                value = None
            target = "topic:" + value if value else None
            relation = "publishes" if method == "publish" else "consumes"
        elif method in VERBS and owner in {"requests", "httpx", "client"}:
            target = endpoint(literal(node, "url") or "")
            relation = "calls_" + method
        elif method in VERBS and owner in {"app", "router"}:
            route = literal(node, "path")
            target = "route:" + method.upper() + " " + route if route else None
            relation = "handles"
        if relation:
            self.edges.append((self.scope, relation, target or f"unresolved:{self.scope}:{node.lineno}", node.lineno))


def extract(path, source):
    if path.endswith(".py"):
        visitor = Extract(path)
        visitor.visit(ast.parse(source))
        return visitor.edges
    return [("doc:" + path, "mentions", url, n)
            for n, line in enumerate(source.splitlines(), 1)
            for match in re.findall(r'https?://[^\s)<>]+', line)
            if (url := endpoint(match.rstrip(".,;")))]


def sources(root):
    def fail(error):
        raise error

    for directory, dirs, names in os.walk(root, onerror=fail):
        dirs[:] = sorted(set(dirs) - SKIP)
        for name in sorted(names):
            if name.endswith((".py", ".md")):
                yield Path(directory) / name


def index(db, root, git_mode=False):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS revisions(prefix TEXT PRIMARY KEY, head TEXT);
        CREATE TABLE IF NOT EXISTS excerpts(path TEXT, line INTEGER, body TEXT, PRIMARY KEY(path,line));
        CREATE TABLE IF NOT EXISTS files(path TEXT PRIMARY KEY, digest TEXT, error TEXT);
        CREATE TABLE IF NOT EXISTS edges(path TEXT, src TEXT, rel TEXT, dst TEXT, line INTEGER);
        CREATE INDEX IF NOT EXISTS outgoing ON edges(src);
        CREATE INDEX IF NOT EXISTS incoming ON edges(dst);
        CREATE INDEX IF NOT EXISTS origin ON edges(path);
        CREATE TABLE IF NOT EXISTS words(path TEXT, term TEXT, node TEXT, PRIMARY KEY(path,term,node));
        CREATE INDEX IF NOT EXISTS lookup ON words(term,node);
    """)
    if not root.is_dir():
        raise ValueError("Expected a directory containing repositories")
    with db:
        db.execute("BEGIN IMMEDIATE")
        if git_mode:
            changed, removed = refresh_git(db, root)
        else:
            db.execute("DELETE FROM revisions")
            changed, removed = refresh_files(db, root)
        errors = db.execute("SELECT path,error FROM files WHERE error IS NOT NULL").fetchall()
    return dict(reindexed=changed, removed=removed, errors=errors)


def refresh_files(db, root):
    old = dict(db.execute("SELECT path,digest FROM files"))
    changed = 0
    for file in sources(root):
        path = str(file.relative_to(root))
        if not file.is_file() or file.is_symlink() or root not in file.resolve().parents:
            continue
        data = file.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        if old.pop(path, None) != digest:
            store_file(db, path, data, digest)
            changed += 1
    for path in old:
        clear(db, path)
    return changed, len(old)


def refresh_git(db, root):
    repos = git_sources.repositories(root, SKIP)
    revisions = dict(db.execute("SELECT prefix,head FROM revisions"))
    # A filesystem index or a switch between single and multiple checkouts
    # has a different path namespace. Reconcile all paths in that case.
    reset = not revisions or ("" in revisions) != ("" in repos)
    stale = set()
    if reset or revisions.keys() - repos.keys():
        stale = {path for path, in db.execute("SELECT path FROM files")
                 if reset or path.partition("/")[0] + "/" not in repos}
    changed = removed = 0
    db.execute("DELETE FROM revisions")
    for prefix, repo in repos.items():
        head = git_sources.git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()
        previous = None if reset else revisions.get(prefix)
        db.execute("INSERT INTO revisions VALUES(?,?)", (prefix, head))
        if head == previous:
            continue
        if previous and subprocess.run(
                ["git", "-C", str(repo), "cat-file", "-e", previous],
                stderr=subprocess.DEVNULL).returncode:
            previous = None
            stale.update(path for path, in db.execute("SELECT path FROM files")
                         if path.startswith(prefix))
        entries = git_sources.changes(repo, previous, head, SKIP)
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


def store_file(db, path, data, digest):
    clear(db, path)
    error = None
    try:
        source = data.decode()
        edges = extract(path, source)
    except (UnicodeError, SyntaxError, RecursionError) as exc:
        edges, error = [], type(exc).__name__
    db.execute("INSERT INTO files VALUES(?,?,?)", (path, digest, error))
    lines = source.splitlines() if edges and path.endswith(".md") else []
    for src, rel, dst, line in edges:
        if rel == "mentions":
            db.execute("INSERT OR IGNORE INTO excerpts VALUES(?,?,?)", (path, line, lines[line-1][:400]))
        db.execute("INSERT INTO edges VALUES(?,?,?,?,?)", (path, src, rel, dst, line))
        for node in (src, dst):
            db.executemany("INSERT OR IGNORE INTO words VALUES(?,?,?)",
                           ((path, t, node) for t in terms(node)))


def clear(db, path):
    for table in ("words", "edges", "files", "excerpts"):
        db.execute(f"DELETE FROM {table} WHERE path=?", (path,))


def query(db, intent, depth=4):
    with db:
        db.execute("BEGIN")
        return traverse(db, intent, depth)


def traverse(db, intent, depth):
    if not isinstance(intent, str) or not 1 <= len(intent) <= 512 or type(depth) is not int or not 1 <= depth <= 6:
        raise ValueError("Provide an intent of 1–512 characters and depth 1–6")
    tokens = sorted(terms(intent))
    if not tokens:
        raise ValueError("Include searchable words")
    placeholders = ",".join("?" for _ in tokens)
    seeds = [row[0] for row in db.execute(f"""
        SELECT node FROM words WHERE term IN ({placeholders})
        GROUP BY node ORDER BY count(DISTINCT term) DESC,node LIMIT 6""", tokens)]
    seen, frontier, facts = set(), set(seeds[:5]), {}
    limited = len(seeds) > 5
    for _ in range(depth):
        following = set()
        for node in sorted(frontier):
            seen.add(node)
            rows = db.execute("""SELECT src,rel,dst,path,line FROM edges
                                 WHERE src=? OR dst=? LIMIT 51""", (node, node))
            for src, rel, dst, path, line in rows:
                if len(facts) >= 50:
                    limited = True
                    break
                facts[src, rel, dst, path, line] = dict(source=src, relation=rel, target=dst,
                                                       evidence=f"{path}:{line}")
                if rel == "mentions":
                    excerpt = db.execute("SELECT body FROM excerpts WHERE path=? AND line=?", (path, line)).fetchone()
                    if excerpt:
                        facts[src, rel, dst, path, line]["untrusted_excerpt"] = excerpt[0]
                following.update((src, dst))
        frontier = following - seen
        if not frontier or len(facts) >= 50:
            break
    urls = {e["target"] for e in facts.values() if e["relation"].startswith("calls_") and e["target"].startswith("url:")}
    documented = {e["target"] for e in facts.values() if e["relation"] == "mentions"}
    return dict(matches=seeds[:5], evidence=list(facts.values()),
                urls_without_docs_in_results=sorted(urls - documented),
                truncated=limited or bool(frontier) or len(facts) >= 50,
                parse_errors=db.execute("SELECT count(*) FROM files WHERE error IS NOT NULL").fetchone()[0],
                scope="Static candidates only. Verify topic identity, partner behavior and current deployments independently.")


TOOL = {
    "name": "analyze_impact",
    "description": "Find candidate dependencies before coding. Use business terms or identifiers. Returns static evidence paths, not verified impact.",
    "inputSchema": {"type": "object", "properties": {
        "intent": {"type": "string", "minLength": 1, "maxLength": 512},
        "depth": {"type": "integer", "minimum": 1, "maximum": 6}},
        "required": ["intent"], "additionalProperties": False}
}


def dispatch(db, request):
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0" or not isinstance(request.get("method"), str):
        return {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Invalid request"}}
    if "id" not in request:
        return
    reply = {"jsonrpc": "2.0", "id": request["id"]}
    method, params = request["method"], request.get("params", {})
    if method == "initialize":
        reply["result"] = dict(protocolVersion="2025-06-18", capabilities={"tools": {}},
                               serverInfo={"name": "depvoyage", "version": "0.1.0"})
    elif method == "ping":
        reply["result"] = {}
    elif method == "tools/list":
        reply["result"] = {"tools": [TOOL]}
    elif method == "tools/call":
        if not isinstance(params, dict) or params.get("name") != TOOL["name"]:
            reply["error"] = dict(code=-32602, message="Unknown tool")
        else:
            try:
                arguments = params.get("arguments")
                if not isinstance(arguments, dict) or not {"intent"} <= arguments.keys() <= {"intent", "depth"}:
                    raise ValueError
                output = query(db, **arguments)
                reply["result"] = {"content": [{"type": "text", "text": json.dumps(output)}]}
            except (ValueError, TypeError):
                reply["result"] = {"isError": True, "content": [{"type": "text", "text": "Invalid intent or depth"}]}
    else:
        reply["error"] = dict(code=-32601, message="Unknown method")
    return reply


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", type=Path, default=Path("dependencies.sqlite"))
    actions = parser.add_subparsers(required=True, dest="action")
    indexing = actions.add_parser("index")
    indexing.add_argument("root", type=Path)
    indexing.add_argument("--git", action="store_true", help="Index committed HEAD snapshots only")
    actions.add_parser("query").add_argument("intent")
    actions.add_parser("serve")
    args = parser.parse_args()
    if args.action == "index":
        result = index(sqlite3.connect(args.db), args.root.resolve(), args.git)
    else:
        db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        if args.action == "serve":
            for line in sys.stdin:
                try:
                    reply = dispatch(db, json.loads(line))
                except json.JSONDecodeError:
                    reply = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
                if reply:
                    print(json.dumps(reply), flush=True)
            return
        result = query(db, args.intent)
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    main()
