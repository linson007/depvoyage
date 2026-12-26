"""Read-only service, package and publication views for the private dashboard."""

import hashlib
import json
import os
import stat
import subprocess
from pathlib import Path

from depvoyage import dashboard_browse, engine, folders, graph, impact, insights, worktrees
from depvoyage.services import Catalog


def file_review(db, path, offset=0, line=1, digest=None):
    """Keep impact, ownership, history and the cited source on one read snapshot."""
    if not isinstance(path, str) or type(line) is not int or not 1 <= line <= 100000000:
        raise ValueError("Select an indexed file and a positive line number.")
    row = db.execute("SELECT path,digest,error FROM files WHERE path=?", (path,)).fetchone()
    if not row or (digest is not None and row[1] != digest):
        raise ValueError("File unavailable or changed. Refresh the file list.")
    catalog = Catalog(db)
    info = impact.file_info(db, catalog, *row)
    info["service"] = catalog.component_name(path)
    sites = []
    catalog.owners(path, sites)
    info["owner_sites"] = [dict(path=p, line=n) for p, n in sites]
    info["code"] = path.endswith(dashboard_browse.CODE)
    gaps = db.execute("SELECT total FROM call_gaps WHERE path=?", (path,)).fetchone()
    info["compiler_gaps"] = gaps[0] if gaps else 0
    source = None
    excerpt = None
    if info["source_available"]:
        source = graph.run(db, "file_at", path=path, revision_id=info["digest"], line=line, count=25)
    elif path.endswith(".depvoyage.jsonl") and not info["error"]:
        try:
            excerpt = graph.get_evidence(db, path, line, info["digest"])["untrusted_excerpt"]
        except ValueError:
            pass  # A manifest can contain uncited lines.
    return {
        "file": info,
        "companions": insights.companions(db, path),
        "symbols": insights.list_symbols(db, path=path, limit=12),
        "source": source,
        "manifest_excerpt": excerpt,
        "history": graph.run(db, "file_history", path=path, limit=5),
        "impact": graph.run(db, "impact_summary", path=path, offset=offset, limit=10),
    }


def local_changes(db, root, offset=0, *, collect=None, query=""):
    """List local Git paths from the managed workspace's active checkouts."""
    if type(offset) is not int or offset < 0:
        raise ValueError("Choose a valid page of changed files.")
    if not isinstance(query, str):
        raise ValueError("Choose a file filter.")
    groups = worktrees.load(db)
    scope = folders.saved(db) or {}
    only = folders.selected(root, scope)
    skip = engine.SKIP.union(scope.get("exclude", ()))
    members = {Path(member) for group in groups.values() for member in group["members"]}
    repositories, shown = [], []
    total, limit = 0, 100
    for name, group in sorted(groups.items()):
        if not group["active"]:
            continue
        active = Path(group["active"])
        directory = root / active
        changes = []
        item = {"name": root.name if name == "." else name, "changes": changes}
        repositories.append(item)

        def visible(path):
            return (only is None or (path.parts[0] if len(path.parts) > 1 else ".") in only) and not (
                skip.intersection(path.parts[:-1])
                or any(
                    parent != active and parent.is_relative_to(active) and parent in members
                    for parent in (path, *path.parents)
                )
            )

        try:
            if (
                directory.resolve() != directory
                or not directory.is_relative_to(root)
                or not (directory / ".git").exists()
                or worktrees.describe(directory)[0] != group["id"]
            ):
                raise ValueError("Checkout moved")
            for code, filename, previous in worktrees.status(directory):
                path = active / filename
                old = active / previous if previous else None
                if not visible(path):
                    if not old or "R" not in code or not visible(old):
                        continue
                    path, code, old = old, code.replace("R", "D"), None
                if collect is not None:
                    collect.add(str(path))
                    continue
                if (
                    query.casefold()
                    not in f"{name} {code} {path} {old if old and visible(old) else ''}".casefold()
                ):
                    continue
                total += 1
                if not offset < total <= offset + limit:
                    continue
                change = dict(path=str(path), code=code, previous=str(old) if old and visible(old) else None)
                changes.append(change)
                shown.append(change)
        except (OSError, subprocess.SubprocessError, ValueError):
            item["error"] = (
                "Could not read Git status for this checkout. Check the checkout or refresh the workspace."
            )

    if shown:
        paths = [change["path"] for change in shown]
        placeholders = ",".join("?" * len(paths))
        indexed = {
            path for (path,) in db.execute(f"SELECT path FROM files WHERE path IN ({placeholders})", paths)
        }
        for change in shown:
            change["indexed"] = change["path"] in indexed
    return {
        "repositories": repositories,
        "total": total,
        "next_offset": offset + limit if offset + limit < total else None,
        "previous_offset": max(0, offset - limit) if offset else None,
    }


def review_snapshot(db, root, paths):
    """Compare only indexed regular files. Reject symlinks at every path component."""
    from contextlib import ExitStack

    metadata = dict(db.execute("SELECT key,value FROM metadata"))
    from depvoyage.staging import owner

    active = {g["active"]: g["members"][g["active"]] for g in worktrees.load(db).values() if g["active"]}
    times = json.loads(metadata.get("checkout_times", "{}"))
    states = []
    for path in paths:
        record = db.execute("SELECT digest FROM files WHERE path=?", (path,)).fetchone()
        if not record:
            continue
        state = "unavailable"
        parts = path.split("/")
        if not path.startswith("@") and not set(parts).intersection(("", "..", ".")):
            try:
                with ExitStack() as stack:
                    parent = None
                    for part in (root, *parts[:-1]):
                        parent = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent)
                        stack.callback(os.close, parent)
                    if stat.S_ISREG(os.stat(parts[-1], dir_fd=parent, follow_symlinks=False).st_mode):
                        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
                        with os.fdopen(fd, "rb") as stream:
                            if stat.S_ISREG(os.fstat(fd).st_mode):
                                digest = hashlib.sha256()
                                for chunk in iter(lambda: stream.read(65536), b""):
                                    digest.update(chunk)
                                state = "unchanged" if digest.hexdigest() == record[0] else "modified"
            except FileNotFoundError:
                state = "missing"
            except OSError:
                pass
        checkout = owner(path, active)
        member = active.get(checkout, {})
        states.append(
            dict(
                path=path,
                state=state,
                digest=record[0],
                checkout=checkout,
                branch=member.get("branch"),
                commit=member.get("commit"),
                indexed=times.get(checkout, metadata.get("full_refresh", metadata.get("refreshed_at"))),
            )
        )
    return dict(indexed=metadata.get("refreshed_at"), files=states)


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
    members = {g["active"]: g["members"][g["active"]] for g in worktrees.load(db).values() if g["active"]}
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
                revision=revisions.get(name) or members.get(name, {}).get("commit"),
                branch=members.get(name, {}).get("branch"),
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


def inventory(db, query="", offset=0, ecosystem="", service="", version="", status=""):
    """Retain all requested ranges for each matching package, including missing versions."""
    if (
        type(offset) is not int
        or offset < 0
        or not all(isinstance(v, str) for v in (query, ecosystem, service, version, status))
    ):
        raise ValueError("Choose package filters and a nonnegative offset")
    catalog = Catalog(db)
    entries, providers = {}, {}
    for name, path in db.execute(
        "SELECT DISTINCT src,path FROM edges WHERE rel='provided_by' ORDER BY src,path"
    ):
        if name.startswith(("npm:", "maven:", "pypi:", "gomod:")):
            providers.setdefault(name, []).append(path)
    for name, path, value in db.execute("""
        SELECT DISTINCT d.dst,d.path,substr(v.dst,length(d.dst)+2)
        FROM edges d LEFT JOIN edges v ON v.path=d.path AND v.rel='requests_version'
           AND v.dst >= d.dst || '@' AND v.dst < d.dst || 'A'
        WHERE d.rel='depends_on'
        AND (d.dst GLOB 'npm:*' OR d.dst GLOB 'maven:*' OR d.dst GLOB 'pypi:*' OR d.dst GLOB 'gomod:*')
        ORDER BY d.dst,d.path"""):
        row = entries.setdefault(name, dict(versions=set(), services=set(), owners=set(), roots=set()))
        row["versions"].add(value)
        row["services"].add(catalog.component_name(path))
        row["roots"].add(catalog.root(path))
        row["owners"].update(catalog.owners(path)[0])
    items = []
    for name, row in entries.items():
        versions = sorted(row["versions"], key=lambda v: (v is None, v))
        multiple = len(row["versions"] - {None}) > 1
        if (
            query.casefold() not in name.casefold()
            or ecosystem
            and not name.startswith(ecosystem + ":")
            or service
            and service not in row["services"]
            or version
            and not any(version.casefold() in (v or "").casefold() for v in versions)
            or status == "multiple"
            and not multiple
            or status == "unknown"
            and None not in versions
            or status == "internal"
            and name not in providers
        ):
            continue
        items.append(
            dict(
                name=name,
                versions=versions,
                services=sorted(row["services"]),
                service_count=len(row["roots"]),
                owners=sorted(row["owners"]),
                multiple=multiple,
                providers=providers.get(name, []),
            )
        )
    result = insights.page(items, offset, 50)
    manifests = [
        dict(path=p, error=e)
        for p, e in db.execute("SELECT path,error FROM files ORDER BY path")
        if Path(p).name in dashboard_browse.MANIFESTS
    ]
    return dict(
        **result,
        packages=[row["name"] for row in result["items"]],
        versions={row["name"]: row["versions"] for row in result["items"]},
        services=sorted({s for row in entries.values() for s in row["services"]}),
        manifests=manifests,
        internal=providers,
    )


def service_map(db, root, offset=0):
    if not isinstance(root, str) or type(offset) is not int or offset < 0:
        raise ValueError("Choose a service and a nonnegative offset")
    catalog = Catalog(db)
    paths = [
        p for (p,) in db.execute("SELECT path FROM files WHERE path NOT GLOB '@*'") if catalog.root(p) == root
    ]
    if not paths:
        raise ValueError("Service unavailable. Reload the catalog.")
    result = insights.architecture(db, "services", root, 0, 1, expanded=True)
    unit = result["items"][0]
    external = [
        dict(path=p, line=line, target=dst)
        for p, line, dst in db.execute(
            "SELECT path,line,dst FROM edges WHERE dst GLOB 'url:*' ORDER BY path,line"
        )
        if catalog.root(p) == root
    ]

    def peers(direction):
        return [dict(peer, service=peer["name"], contract=peer["via"]) for peer in unit[direction]]

    return dict(
        name=unit["name"],
        root=root,
        external=external,
        entry=unit["path"],
        dependencies=peers("dependencies"),
        dependents=peers("dependents"),
        impact=impact.from_paths(db, paths, offset=offset),
    )


def services(db, query="", offset=0, status="", sort=""):
    catalog = Catalog(db)
    items = []
    for g in dashboard_browse.coverage(db, catalog)["groups"]:
        root = g["root"]
        if (
            query.casefold() not in (root + " " + g["service"]).casefold()
            or status == "unowned"
            and not g["unowned"]
        ):
            continue
        g["identity"] = (
            "Registry"
            if root in catalog.declared_paths
            else "Application name"
            if root in catalog.applications
            else "Backstage"
            if len(catalog.catalog.get(root, ())) == 1
            else "Inferred"
        )
        g["metadata"] = catalog.declared_paths.get(root, {})
        items.append(g)
    items.sort(
        key=lambda g: (-(g["errors"] + g["unowned"]) if sort == "risk" else 0, g["service"], g["root"])
    )
    return insights.page(items, offset, 50)
