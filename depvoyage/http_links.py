"""Materialize qualified routes and method-specific HTTP joins from indexed syntax."""

import json
import re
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

    mounts = defaultdict(set)
    for module, prefix in db.execute("SELECT symbol,node FROM bindings WHERE role='svc_mount'"):
        mounts[module].add(prefix)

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
        elif mounts and path.endswith((".js", ".mjs", ".cjs", ".jsx", ".ts", ".tsx")):
            module = path.rpartition(".")[0]
            found = mounts.get(module) or mounts.get(module.removesuffix("/index"), set())
            if len(found) == 1:
                route = next(iter(found)) + (route if route != "/" else "")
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

    link_clients(db, groups)


def segments(route):
    """Normalize framework parameters. A partial segment also acts as a parameter."""
    parts = re.sub(r"\{[^/{}]*\}|<[^/<>]*>", "{}", route).split("/")
    return tuple("{}" if "{}" in p or re.match(r":\w", p) else p for p in parts)


def match(templates, wanted):
    """Prefer literal segments, as routers do. Keep every equally specific handler."""
    best = []
    score = -1
    for parts, handler in templates:
        if len(parts) != len(wanted) or any(a != b and a != "{}" for a, b in zip(parts, wanted)):
            continue
        exact = sum(p != "{}" for p in parts)
        if exact > score:
            best, score = [], exact
        if exact == score:
            best.append(handler)
    return best


def link_clients(db, groups):
    """Join through service IDs, keeping client and handler evidence independently scoped."""
    from depvoyage import services
    from depvoyage.worktrees import load

    catalog = services.Catalog(db)
    claims = catalog.claims()
    team = db.execute("SELECT value FROM metadata WHERE key='team_hosts'").fetchone()
    if team:
        for host, folder in json.loads(team[0]).items():
            claims[host][services.DECLARED].add(folder + "/")
    aliases = {group["active"]: name for name, group in load(db).items() if name != group["active"]}
    handlers = defaultdict(list)
    modules = defaultdict(set)
    for (verb, route), rows in groups.items():
        for path, owner, line in rows:
            top = path.partition("/")[0] + "/" if "/" in path else path
            handlers[top].append((path, verb, segments(route), owner, line))
            host = top.rstrip("/") if "/" in path else Path(path).stem
            prefix = top
            checkout = next((str(p) for p in Path(path).parents if str(p) in aliases), None)
            if checkout:
                host, prefix = aliases[checkout].split("/")[0], checkout + "/"
            claims[host.lower()][services.FOLDER].add(prefix)
            module = catalog.module(path)
            if module and module != top:
                modules[module.rstrip("/").rpartition("/")[2].lower()].add(module)
    for name, prefixes in modules.items():
        claims[name][services.MODULE].update(prefixes)
    index = {}

    def templates(prefix):
        if prefix not in index:
            top = prefix.partition("/")[0] + "/" if "/" in prefix else prefix
            rows = handlers[top] if prefix else [r for group in handlers.values() for r in group]
            by_verb = defaultdict(lambda: defaultdict(list))
            for path, verb, parts, owner, line in rows:
                if path.startswith(prefix):
                    by_verb[verb][len(parts)].append((parts, (path, verb, owner, line)))
            index[prefix] = by_verb
        return index[prefix]

    def resolve_host(host):
        """Use the strongest evidence level. Conflicting claims leave the host unknown."""
        for level in sorted(claims.get(host, ())):
            prefixes = {p for p in claims[host][level] if templates(p)}
            if level == services.DECLARED or prefixes:
                # Several worktree or root-file claims historically share a folder name.
                return (level, prefixes) if len(prefixes) == 1 or level == services.FOLDER else (level, set())
        return None, set()

    links = set()

    def join(path, src, line, verb, host, route, exact=None):
        host = services.workload(host)
        redirected = catalog.gateway(host, route)
        if redirected:
            level, prefixes, route = services.DECLARED, {redirected[0]["path"]}, redirected[1]
        else:
            level, prefixes = resolve_host(host)
        parts = segments(route)
        for prefix in prefixes:
            available = templates(prefix)
            verbs = (verb, "ANY") if verb != "HTTP" else tuple(available)
            found = match(
                [t for v in verbs if v in available for t in available[v].get(len(parts), ())], parts
            )
            if verb == "HTTP" and len({v for _, v, _, _ in found}) != 1:
                continue
            for handler, served, owner, n in found:
                # Feign and WebClient names must not contradict a visible application name.
                application = catalog.applications.get(catalog.module(handler))
                if exact and application and (level == services.FOLDER or handler.endswith(".java")):
                    # spring_links already joins a Java handler through its application name.
                    continue
                method = served if verb == "HTTP" else verb
                key = exact or endpoint(method if method != "ANY" else "GET", host, "/".join(parts))
                if key:
                    links.add((handler, key, "http_handler", owner, n))
                    if not exact:
                        links.add((path, src, "http_client", key, line))

    for path, src, rel, dst, line in db.execute(
        "SELECT path,src,rel,dst,line FROM edges WHERE rel GLOB 'calls_*' AND dst GLOB 'url:*'"
    ):
        url = urlsplit(dst[4:])
        join(path, src, line, rel[6:].upper(), url.hostname, url.path or "/")
    facts = services.settings(db)
    for path, symbol, src, line in db.execute(
        "SELECT path,symbol,node,line FROM bindings WHERE role='svc_url'"
    ):
        verb, key, suffix, default = json.loads(symbol)
        base = services.reference(catalog, facts, path, key, "url")
        base = base[4:] if base else default
        if base:
            url = urlsplit(base.rstrip("/") + suffix if suffix else base)
            if url.hostname:
                join(path, src, line, verb, url.hostname, url.path or "/")
    for path, src, dst, line in db.execute(
        "SELECT path,src,dst,line FROM edges WHERE rel IN ('feign_calls','webclient_calls') AND dst GLOB 'service-http:*'"
    ):
        verb, _, address = dst[13:].partition(" ")
        host, _, route = address.partition("/")
        join(path, src, line, verb, host, "/" + route, dst)
    db.execute("DELETE FROM edges WHERE rel='http_handler'")
    db.executemany("INSERT INTO edges VALUES(?,?,?,?,?)", sorted(links))
