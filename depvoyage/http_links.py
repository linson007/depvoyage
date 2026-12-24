"""Materialize qualified routes and method-specific HTTP joins from indexed syntax."""

from collections import defaultdict
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage.spring_links import endpoint


def resolve(db):
    from depvoyage.engine import store_edge

    prefixes = defaultdict(set)
    for path, value in db.execute("SELECT path,dst FROM edges WHERE rel='context_path'"):
        prefixes[
            path.split("src/main/resources/")[0] if "src/main/resources/" in path else str(Path(path).parent)
        ].add(value)

    groups = defaultdict(list)
    for path, raw, owner, line in db.execute(
        "SELECT path,symbol,node,line FROM bindings WHERE role='http_route'"
    ):
        verb, _, route = raw[6:].partition(" ")
        if path.endswith(".java"):
            module = path.split("src/main/java/")[0] if "src/main/java/" in path else str(Path(path).parent)
            settings = prefixes[module]
            if len(settings) == 1:
                route = next(iter(settings)).rstrip("/") + route
        groups[verb, route].append((path, owner, line))

    db.execute("DELETE FROM edges WHERE rel='http_client'")
    for (verb, route), rows in groups.items():
        for path, owner, line in rows:
            # Preserve the historical node for unambiguous routes and manifest joins.
            target = f"route:{verb} {route}" if len(rows) == 1 else f"scoped-route:{verb} {path} {route}"
            old = db.execute(
                "SELECT dst FROM edges WHERE path=? AND src=? AND rel='handles' AND line=? AND (dst LIKE ? OR dst LIKE ?)",
                (path, owner, line, f"route:{verb} %", f"scoped-route:{verb} %"),
            ).fetchone()
            if not old or old[0] == target:
                continue
            db.execute(
                "DELETE FROM edges WHERE path=? AND src=? AND rel='handles' AND line=? AND dst=?",
                (path, owner, line, old[0]),
            )
            db.execute("DELETE FROM words WHERE path=? AND node=?", (path, old[0]))
            db.execute("DELETE FROM concepts WHERE path=? AND node=?", (path, old[0]))
            store_edge(db, path, owner, "handles", target, line)

    # Join through service IDs, keeping client and handler evidence independently scoped.
    from depvoyage.worktrees import load

    aliases = {group["active"]: name for name, group in load(db).items() if name != group["active"]}
    handlers = set()
    for (verb, route), rows in groups.items():
        for path, owner, line in rows:
            host = path.split("/")[0] if "/" in path else Path(path).stem
            if aliases:
                checkout = next((str(p) for p in Path(path).parents if str(p) in aliases), None)
                if checkout:
                    host = aliases[checkout].split("/")[0]
            handlers.add((host.lower(), verb, route, owner, path, line))
    clients = defaultdict(list)
    for path, src, rel, dst, line in db.execute(
        "SELECT path,src,rel,dst,line FROM edges WHERE rel GLOB 'calls_*' AND dst GLOB 'url:*'"
    ):
        url = urlsplit(dst[4:])
        clients[url.hostname, rel[6:].upper(), url.path or "/"].append((path, src, line))
    links = set()
    for host, verb, route, owner, path, line in handlers:
        for method in ("GET", "POST", "PUT", "DELETE", "PATCH") if verb == "ANY" else (verb,):
            if (host, method, route) not in clients:
                continue
            key = endpoint(method, host, route)
            if key:
                links.add((path, key, "http_handler", owner, line))
                for client, src, n in clients[host, method, route]:
                    links.add((client, src, "http_client", key, n))
    db.execute("DELETE FROM edges WHERE rel='http_handler'")
    db.executemany("INSERT INTO edges VALUES(?,?,?,?,?)", sorted(links))
