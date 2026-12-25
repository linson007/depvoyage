"""Read-only service, package and publication views for the private dashboard."""

import json

from depvoyage import graph, impact, insights
from depvoyage.services import Catalog


def file_review(db, path, offset=0, line=1, digest=None):
    """Keep impact, ownership, history and the cited source on one read snapshot."""
    if not isinstance(path, str) or type(line) is not int or not 1 <= line <= 100000000:
        raise ValueError("Select an indexed file and a positive line number.")
    row = db.execute("SELECT path,digest,error FROM files WHERE path=?", (path,)).fetchone()
    if not row or (digest is not None and row[1] != digest):
        raise ValueError("File unavailable or changed. Refresh the file list.")
    info = impact.file_info(db, Catalog(db), *row)
    source = None
    if info["source_available"]:
        source = graph.run(db, "file_at", path=path, revision_id=info["digest"], line=line, count=25)
    return {
        "file": info,
        "companions": insights.companions(db, path),
        "symbols": insights.list_symbols(db, path=path, limit=12),
        "source": source,
        "history": graph.run(db, "file_history", path=path, limit=5),
        "impact": graph.run(db, "impact_summary", path=path, offset=offset, limit=10),
    }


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
    page = names[:50]
    versions = {name: [] for name in page}
    if page:
        # Match the manifest as well as the package, retaining unversioned declarations.
        placeholders = ",".join("?" for _ in page)
        for name, version in db.execute(
            f"""SELECT DISTINCT d.dst, substr(v.dst, length(d.dst) + 2) AS version
                FROM edges d LEFT JOIN edges v ON v.path=d.path AND v.rel='requests_version'
                  AND v.dst >= d.dst || '@' AND v.dst < d.dst || 'A'
                WHERE d.rel='depends_on' AND d.dst IN ({placeholders})
                ORDER BY d.dst, version IS NULL, version""",
            page,
        ):
            versions[name].append(version)
    return dict(packages=page, versions=versions, next_offset=offset + 50 if len(names) > 50 else None)


def service_map(db, root, offset=0):
    if not isinstance(root, str) or type(offset) is not int or offset < 0:
        raise ValueError("Choose a service and a nonnegative offset")
    catalog = Catalog(db)
    paths = [p for (p,) in db.execute("SELECT path FROM files") if catalog.root(p) == root]
    if not paths:
        raise ValueError("Service unavailable. Reload the catalog.")
    providers, consumers = insights.endpoints(db, catalog)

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
