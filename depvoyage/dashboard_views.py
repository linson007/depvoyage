"""Read-only service, package and publication views for the private dashboard."""

import json
from collections import defaultdict

from depvoyage import impact
from depvoyage.services import Catalog


def freshness(db):
    meta = dict(db.execute("SELECT key,value FROM metadata"))
    times = json.loads(meta.get("checkout_times", "{}"))
    pending = json.loads(meta.get("hub_pending", "{}"))
    rejected = json.loads(meta.get("hub_rejected", "{}"))
    stale = impact.stale_repositories(meta)
    revisions = {p.rstrip("/") or ".": rev for p, rev in db.execute("SELECT prefix,head FROM revisions")}
    for shard in json.loads(meta.get("shards", "{}")).values():
        for prefix in shard["prefixes"]:
            times[prefix.rstrip("/")] = shard["refreshed_at"]
    names = set(times) | set(revisions) | stale | set(json.loads(meta.get("checkout_stats", "{}")))
    manifest = json.loads(meta.get("hub_manifest", "{}"))
    repositories = []
    for name in sorted(names):
        waiting = pending.get(name)
        target = waiting.get("revision") if isinstance(waiting, dict) else waiting
        if name in rejected and name in manifest:
            target = manifest[name][1]
        status = (
            "rejected"
            if name in rejected
            else "pending"
            if waiting
            else "stale"
            if name in stale
            else "indexed"
        )
        repositories.append(
            dict(
                name=name,
                revision=revisions.get(name),
                target=target,
                status=status,
                error=rejected.get(name),
                published=times.get(name, meta.get("full_refresh")),
            )
        )
    return dict(
        mode="replica" if "replica" in meta else meta.get("mode"),
        environment=meta.get("hub_environment"),
        sequence=meta.get("hub_sequence"),
        synced=meta.get("hub_synced_at"),
        refreshed=meta.get("refreshed_at"),
        repositories=repositories,
    )


def inventory(db, query="", offset=0):
    if type(offset) is not int or offset < 0 or not isinstance(query, str):
        raise ValueError("Choose a package filter and a nonnegative offset")
    names = [
        name
        for (name,) in db.execute(
            """SELECT DISTINCT dst FROM edges WHERE rel='depends_on'
           AND (dst GLOB 'npm:*' OR dst GLOB 'maven:*' OR dst GLOB 'pypi:*' OR dst GLOB 'gomod:*')
           AND instr(lower(dst),lower(?)) ORDER BY dst LIMIT 51 OFFSET ?""",
            (query, offset),
        )
    ]
    return dict(packages=names[:50], next_offset=offset + 50 if len(names) > 50 else None)


# Join the declared contract to its consumers. Keep direction independent of
# whether the contract is stored on the source or target side of a graph edge.
PROVIDERS = {
    "http_handler",
    "spring_handler",
    "grpc_handler",
    "grpc_go_handler",
    "go_http_handler",
    "publishes",
    "defines_table",
    "writes_table",
    "provided_by",
    "resolves_field",
    "defined_in",
}
CONSUMERS = {
    "http_client",
    "feign_calls",
    "webclient_calls",
    "grpc_calls",
    "consumes",
    "reads_table",
    "depends_on",
    "uses_operation",
    "uses_symbol",
}


def service_map(db, root, offset=0):
    if not isinstance(root, str) or type(offset) is not int or offset < 0:
        raise ValueError("Choose a service and a nonnegative offset")
    catalog = Catalog(db)
    paths = [p for (p,) in db.execute("SELECT path FROM files") if catalog.root(p) == root]
    if not paths:
        raise ValueError("Service unavailable. Reload the catalog.")
    providers, consumers = defaultdict(dict), defaultdict(dict)
    roles = sorted(PROVIDERS | CONSUMERS)
    marks = ",".join("?" * len(roles))
    for path, src, rel, dst in db.execute(
        f"SELECT path,src,rel,dst FROM edges WHERE rel IN ({marks})", roles
    ):
        if path.startswith("@") or dst.startswith("unresolved:"):
            continue
        owner = catalog.root(path)
        if rel in CONSUMERS:
            consumers[dst][owner] = catalog.service(path)
        else:
            contract = dst if rel in ("publishes", "defines_table", "writes_table", "resolves_field") else src
            providers[contract][owner] = catalog.service(path)

    def neighbors(first, second):
        found = {}
        for contract, endpoints in first.items():
            if root in endpoints:
                for peer, name in second.get(contract, {}).items():
                    if peer != root:
                        found.setdefault(peer, dict(root=peer, service=name, contract=contract))
        return sorted(found.values(), key=lambda item: (item["service"], item["root"]))

    return dict(
        name=catalog.service(paths[0]),
        root=root,
        dependencies=neighbors(consumers, providers),
        dependents=neighbors(providers, consumers),
        impact=impact.from_paths(db, paths, offset=offset),
    )
