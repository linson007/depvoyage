"""Count every reachable dependent, then page through services and teams."""

import json
import re
from collections import defaultdict
from copy import deepcopy
from typing import Any, Iterator

from depvoyage import change_evidence, evidence as evidence_info
from depvoyage.assessment import ImpactOptions, ImpactResult, assess
from depvoyage.relations import PROVENANCE, PROVIDER, SOURCE_DEPENDS, TARGET_DEPENDS
from depvoyage.services import Catalog
from depvoyage.test_selection import (
    exclude_from_package,
    is_support,
    is_test,
    java_tests,
    recommendations,
    test_info,
)

LANGUAGES = ("java", "kotlin", "typescript", "javascript", "go", "python")
EDGE_LIMIT = 100000
SEEDS = 20000


def source_depends(rel: str) -> bool:
    return rel in SOURCE_DEPENDS or rel.startswith("calls_")


def batches(items, size=400):
    items = list(items)
    for i in range(0, len(items), size):
        yield items[i : i + size]


def adjacent(db, nodes):
    """Yield (affected node, cause, evidence) for one breadth-first level."""
    for batch in batches(nodes):
        marks = ",".join("?" * len(batch))
        for path, src, rel, dst, line in db.execute(
            f"SELECT path,src,rel,dst,line FROM edges WHERE dst IN ({marks})", batch
        ):
            if source_depends(rel):
                yield src, dst, (path, line, src, rel, dst)
        for path, src, rel, dst, line in db.execute(
            f"SELECT path,src,rel,dst,line FROM edges WHERE src IN ({marks})", batch
        ):
            if rel in TARGET_DEPENDS:
                yield dst, src, (path, line, src, rel, dst)
        for src, rel, dst, path, line in db.execute(
            f"""SELECT r.node,r.role,d.node,r.path,r.line FROM bindings d JOIN bindings r ON r.symbol=d.symbol
                WHERE d.node IN ({marks}) AND r.role IN ('py_calls','py_receiver','imports_symbol')
                AND (d.role IN ('definition','alias_definition') OR (d.role='package_definition'
                  AND substr(d.path,1,instr(d.path,'/')) != substr(r.path,1,instr(r.path,'/'))))""",
            batch,
        ):
            yield src, dst, (path, line, src, rel, dst)


def packages(db, paths, catalog):
    """A source file ships in the package that its closest build manifest publishes."""
    published = {}
    for node, manifest in db.execute("SELECT src,path FROM edges WHERE rel='provided_by'"):
        published.setdefault(manifest.rpartition("/")[0], set()).add(node)
    found = set()
    annotated = java_tests(db)
    for path in paths:
        if not path.endswith((".md", ".txt")) and not exclude_from_package(path, annotated):
            found.update(published.get(catalog.module(path).rstrip("/"), ()))
    return found


def path_nodes(db, paths, catalog=None):
    """Start from every fact whose declaration belongs to these files."""
    paths = list(paths)
    found = packages(db, paths, catalog or Catalog(db))
    for path in paths:
        for language in LANGUAGES:
            # A leaf function appears only as the target of its callers.
            start = f"{language}:{path}."
            found.update(
                node
                for (node,) in db.execute(
                    "SELECT DISTINCT dst FROM edges WHERE dst>=? AND dst<?", (start, start[:-1] + "/")
                )
            )
    for batch in batches(paths):
        marks = ",".join("?" * len(batch))
        found.update(
            node
            for (node,) in db.execute(
                f"SELECT node FROM bindings WHERE role IN ('spring_proof','spring_client_proof') AND symbol IN ({marks})",
                batch,
            )
        )
        for path, src, rel, dst in db.execute(
            f"SELECT path,src,rel,dst FROM edges WHERE path IN ({marks})", batch
        ):
            if src.startswith(("value:", "condition:", "raise:", "unresolved:")):
                continue
            if rel == "internally_calls":
                continue
            if rel in PROVIDER and rel not in ("implements", "resolves_to", "provided_by"):
                found.update((src, dst))
            elif path in src or rel in TARGET_DEPENDS:
                found.add(src)
            if rel == "provided_by":
                found.add(dst)
        found.update(
            node
            for (node,) in db.execute(
                f"SELECT node FROM bindings WHERE path IN ({marks}) AND role IN ('definition','class_definition')",
                batch,
            )
        )
    return found


def traverse(db, seeds, depth, catalog, *, parents=None):
    """Visit all dependents within depth. Track service crossings, not raw hops."""
    seen = {node: None for node in seeds}
    frontier = list(seeds)
    rows = {}
    reasons = set()
    for level in range(1, depth + 1):
        following = []
        for node, cause, evidence in adjacent(db, frontier):
            if evidence not in rows:
                if len(rows) >= EDGE_LIMIT:
                    reasons.add("edge_limit")
                    break
                rows[evidence] = level
            if node not in seen:
                if parents is not None:
                    parents[node] = cause
                seen[node] = level
                following.append(node)
        frontier = following
        if not frontier or reasons:
            break
    else:
        if any(node not in seen for node, _, _ in adjacent(db, frontier)):
            reasons.add("depth_limit")
    return seen, rows, sorted(reasons)


def stale_repositories(metadata):
    stale = set()
    for field in ("hub_pending", "hub_rejected"):
        stale.update(json.loads(metadata.get(field, "{}")))
    for shard in json.loads(metadata.get("shards", "{}")).values():
        if shard.get("stale"):
            stale.update(prefix.rstrip("/") for prefix in shard["prefixes"])
    return stale


def summarize(
    db,
    seeds,
    depth=8,
    group_by="service",
    offset=0,
    limit=50,
    origin=(),
    suggest=False,
    *,
    detail=None,
) -> ImpactResult:
    return next(_summary_pages(db, seeds, depth, group_by, offset, limit, origin, suggest, detail=detail))


def _summary_pages(
    db, seeds, depth, group_by, offset, limit, origin=(), suggest=False, *, detail=None
) -> Iterator[ImpactResult]:
    """Traverse and aggregate once. Materialize only the requested page's citations."""
    catalog = Catalog(db)
    parents: dict[str, str] = {}
    _, rows, reasons = traverse(db, seeds, depth, catalog, parents=parents)
    discover_origins = not origin
    origin = set(origin)
    if discover_origins:
        for n in seeds:
            if n.startswith("file:") and db.execute("SELECT 1 FROM files WHERE path=?", (n[5:],)).fetchone():
                origin.add(n[5:])
        # The file that declares a starting node is the source of the change.
        for batch in batches(seeds):
            marks = ",".join("?" * len(batch))
            for path, src, rel, dst in db.execute(
                f"SELECT path,src,rel,dst FROM edges WHERE src IN ({marks})", batch
            ):
                if rel in TARGET_DEPENDS or path in src:
                    origin.add(path)
    home = {catalog.root(path) for path in origin}
    affected: dict[str, dict[str, Any]] = {}
    owners_by_path = {}
    for (path, line, src, rel, dst), level in rows.items():
        if rel in PROVIDER or rel in TARGET_DEPENDS or path.startswith("@"):
            continue
        root = catalog.root(path)
        entry = affected.get(root)
        if entry is None:
            entry = affected[root] = {
                "service": catalog.service(path),
                "root": root,
                "owners": set(),
                "owner_source": None,
                "hops": level,
                "files": set(),
                "relations": set(),
                "facts": [],
            }
        if path not in entry["files"]:
            owners, source = catalog.owners(path)
            entry["owners"].update(owners)
            entry["owner_source"] = entry["owner_source"] or source
            owners_by_path[path] = owners
        entry["hops"] = min(entry["hops"], level)
        entry["files"].add(path)
        entry["relations"].add(rel)
        entry["facts"].append((level, path, line, src, rel, dst))
    external = [entry for root, entry in affected.items() if root not in home]
    teams = sorted({owner for entry in external for owner in entry["owners"]})
    totals = {
        "services": len(external),
        "teams": len(teams),
        "files": len({path for entry in external for path in entry["files"]}),
        "unowned_services": sum(not entry["owners"] for entry in external),
        "own_service_files": len(
            {path for root, entry in affected.items() if root in home for path in entry["files"]}
        ),
    }

    def chain(src, rel, dst):
        caller, cause = (dst, src) if rel in TARGET_DEPENDS else (src, dst)
        nodes = [caller, cause]
        while nodes[-1] in parents and len(nodes) <= depth:
            nodes.append(parents[nodes[-1]])
        return list(reversed(nodes))

    def cite(entry, count=3):
        result = []
        for _, path, line, src, rel, dst in sorted(entry["facts"])[:count]:
            digest = db.execute("SELECT digest FROM files WHERE path=?", (path,)).fetchone()
            result.append(
                {
                    "path": path,
                    "line": line,
                    "digest": digest[0] if digest else None,
                    "source": src,
                    "relation": rel,
                    "provenance": PROVENANCE.get(rel, "static"),
                    "quality": evidence_info.quality(rel, dst),
                    "chain": chain(src, rel, dst),
                    "target": dst,
                }
            )
        return result

    if group_by == "team":
        by_team = defaultdict(list)
        for entry in external:
            subsets = defaultdict(list)
            for fact in entry["facts"]:
                for owner in owners_by_path[fact[1]] or ["(no owner found)"]:
                    subsets[owner].append(fact)
            for owner, facts in subsets.items():
                by_team[owner].append(
                    dict(
                        entry,
                        facts=facts,
                        hops=min(f[0] for f in facts),
                        files={f[1] for f in facts},
                    )
                )
        ordered_teams = sorted(by_team.items(), key=lambda kv: (-len(kv[1]), kv[0]))
        count = len(ordered_teams)
    else:
        ordered = sorted(
            external,
            key=lambda e: (e["hops"], -len(e["files"]), e["service"], e["root"]),
        )
        count = len(ordered)
    unresolved: dict[str, int] = defaultdict(int)
    for path, unresolved_count in db.execute(
        "SELECT path,count(*) FROM edges WHERE dst GLOB 'unresolved:*' GROUP BY path"
    ):
        unresolved[catalog.root(path)] += unresolved_count
    metadata = dict(
        db.execute(
            "SELECT key,value FROM metadata WHERE key IN ('hub_pending','hub_rejected','shards','refreshed_at','compilers','generation')"
        )
    )
    stale = stale_repositories(metadata)
    if any(root.partition("/")[0] in stale for root in home | set(affected)):
        reasons.append("stale_repository")
    errors: dict[str, int] = defaultdict(int)
    for (path,) in db.execute("SELECT path FROM files WHERE error IS NOT NULL"):
        errors[catalog.root(path)] += 1
    result: ImpactOptions = {
        "totals": totals,
        "group_by": group_by,
        "groups": [],
        "own_service_evidence": cite(
            {"facts": [fact for root in home if root in affected for fact in affected[root]["facts"]]}
        ),
        "next_offset": None,
        "complete": not reasons,
        "search_incomplete": reasons,
        "parse_errors": {
            "in_scope": sum(n for root, n in errors.items() if root in home or root in affected),
            "elsewhere": sum(n for root, n in errors.items() if root not in home and root not in affected),
        },
        # Any of these calls could reach the changed code.
        "unresolved_calls": {
            "total": sum(unresolved.values()),
            "services": len(unresolved),
        },
        "scope": "Candidate dependents. Totals count every match before paging. Missing links do not establish safety.",
    }
    compiler_gaps = db.execute("SELECT coalesce(sum(total),0) FROM call_gaps").fetchone()[0]
    if suggest and origin:
        result["tests"] = recommendations(db, catalog, origin, rows)
    analysis = assess(
        result,
        metadata.get("refreshed_at"),
        json.loads(metadata.get("compilers", "[]")),
        compiler_gaps,
        change_evidence.visible_generation(db, metadata.get("generation")),
    )

    def sampling(total, shown):
        return {"total": total, "shown": shown, "omitted": total - shown, "sampled": shown < total}

    common = ImpactResult(**result, analysis=analysis)
    common["own_citations"] = sampling(
        sum(len(affected[root]["facts"]) for root in home if root in affected),
        len(common["own_service_evidence"]),
    )
    while True:
        if group_by == "team":
            groups = [
                {
                    "team": team,
                    "service_count": len(entries),
                    "services": sorted(entry["service"] for entry in entries)[:50],
                    "files": len({path for entry in entries for path in entry["files"]}),
                    "evidence": cite(min(entries, key=lambda e: (e["hops"], e["root"])), 2),
                }
                for team, entries in ordered_teams[offset : offset + limit]
            ]
        else:
            groups = [
                {
                    "service": entry["service"],
                    "root": entry["root"],
                    "owners": sorted(entry["owners"]),
                    "owner_source": entry["owner_source"],
                    "hops": entry["hops"],
                    "files": len(entry["files"]),
                    "relations": sorted(entry["relations"]),
                    "evidence": cite(entry),
                }
                for entry in ordered[offset : offset + limit]
            ]
            if detail == "files":
                # Bound extra response size even for very large fan-out.
                remaining = 2048
                for group, entry in zip(groups, ordered[offset : offset + limit]):
                    if len(entry["files"]) <= remaining:
                        group["member_paths"] = sorted(entry["files"])
                        remaining -= len(entry["files"])
        for index, group in enumerate(groups, offset):
            total = (
                sum(len(e["facts"]) for e in ordered_teams[index][1])
                if group_by == "team"
                else len(ordered[index]["facts"])
            )
            group["citations"] = sampling(total, len(group["evidence"]))
        page = deepcopy(common)
        page["groups"] = groups
        offset += limit
        page["next_offset"] = offset if offset < count else None
        yield page
        if offset >= count:
            return


def impact_summary(
    db,
    node=None,
    nodes=None,
    path=None,
    service=None,
    depth=8,
    group_by="service",
    offset=0,
    limit=50,
    paths=None,
    detail=None,
) -> ImpactResult:
    """Accept one starting point so totals describe a single change."""
    if sum(value is not None for value in (node, nodes, path, paths, service)) != 1:
        raise ValueError("Choose exactly one of node, nodes, path, paths or service")
    if detail and (nodes is None or group_by != "service"):
        raise ValueError("File membership detail requires nodes grouped by service")
    if paths is not None:
        if not paths:
            raise ValueError("Provide at least one indexed path")
        requested = sorted(set(paths))
        marks = ",".join("?" * len(requested))
        visible = [
            p
            for (p,) in db.execute(
                f"SELECT path FROM files WHERE path IN ({marks}) ORDER BY path",
                requested,
            )
        ]
        result = from_paths(db, visible, depth, group_by, offset, limit, suggest=True)
        result["unknown_paths"] = sorted(set(requested) - set(visible))
        if visible and result["unknown_paths"]:
            result["search_incomplete"].append("unknown_start")
            sync_coverage(result)
        catalog = Catalog(db)
        result["changed_services"] = sorted({catalog.service(p) for p in visible})
        result["changed_owners"] = sorted({owner for p in visible for owner in catalog.owners(p)[0]})
        append_removals(db, result, requested)
        return result
    if node or nodes is not None:
        selected = nodes if nodes is not None else [node]
        return next(node_pages(db, selected, depth, group_by, offset, limit, detail))
    else:
        if path:
            origin = [path]
            known = bool(db.execute("SELECT 1 FROM files WHERE path=?", (path,)).fetchone())
        else:
            catalog = Catalog(db)
            # A leaf module can contain only definitions. Match the same files
            # as list_services and the dashboard, even without outgoing edges.
            origin = [
                p
                for (p,) in db.execute("SELECT path FROM files WHERE path NOT GLOB '@*'")
                if catalog.service(p) == service
            ]
            if len({catalog.root(p) for p in origin}) > 1:
                raise ValueError(
                    "Several folders use this service name. Choose a path or declare the services."
                )
            known = bool(origin)
        result = from_paths(
            db,
            origin if known else [],
            depth,
            group_by,
            offset,
            limit,
            suggest=bool(path),
        )
        if path:
            append_removals(db, result, [path])
        return result


def node_pages(
    db, nodes, depth=8, group_by="service", offset=0, limit=50, detail=None
) -> Iterator[ImpactResult]:
    """Consume within one read transaction. Never retain results across requests."""
    if limit < 1:
        raise ValueError("Choose a positive page size.")
    if not nodes:
        raise ValueError("Provide at least one node")
    seeds = sorted(set(nodes))
    # File placeholders are also sent for SCIP lookup. A file can be indexed
    # without any SCIP occurrences, so check its existence separately.
    unknown = []
    for n in seeds:
        if n.startswith("file:") and db.execute("SELECT 1 FROM files WHERE path=?", (n[5:],)).fetchone():
            continue
        elif not (
            db.execute("SELECT 1 FROM edges WHERE src=? OR dst=? LIMIT 1", (n, n)).fetchone()
            or db.execute("SELECT 1 FROM bindings WHERE node=? LIMIT 1", (n,)).fetchone()
        ):
            unknown.append(n)
    known = len(unknown) < len(seeds)
    for result in _summary_pages(db, seeds, depth, group_by, offset, limit, detail=detail):
        if unknown and known:
            result["search_incomplete"].append("unknown_start")
        result["unknown_nodes"] = list(unknown)
        coverage(result, known, len(seeds), 0)
        result["snapshot_info"] = dict(evidence_info.snapshot(db, dict(result)))
        yield result


def from_paths(db, paths, depth=8, group_by="service", offset=0, limit=50, *, suggest=False) -> ImpactResult:
    candidates = sorted(path_nodes(db, paths))
    seeds = candidates[:SEEDS]
    result = summarize(db, seeds, depth, group_by, offset, limit, paths, suggest)
    return coverage(result, bool(paths), len(seeds), len(candidates) - len(seeds))


def append_removals(db, result: ImpactResult, paths):
    items = change_evidence.read(db, paths)
    if items:
        result["removed_contracts"] = items[:20]
        analysis = result["analysis"]
        analysis["warnings"].append("removed_contract")
        if len(items) > 20 or any(item["truncated"] for item in items):
            analysis["warnings"].append("prior_evidence_truncated")
        analysis["evidence"] = "limited"


def sync_coverage(result: ImpactResult) -> None:
    result["complete"] = not result["search_incomplete"]
    analysis = result["analysis"]
    result["analysis"] = assess(
        result,
        analysis["indexed_at"],
        analysis["enabled_compilers"],
        analysis["compiler_gaps"],
        analysis["generation"],
    )


def coverage(result: ImpactResult, known: bool, examined: int, omitted: int) -> ImpactResult:
    result["status"] = "ok" if known else "unknown_start"
    if omitted:
        result["search_incomplete"].append("seed_limit")
    if not known:
        result["search_incomplete"].append("unknown_start")
    sync_coverage(result)
    result["omitted_seeds"] = omitted
    result["seeds"] = examined
    return result


def package_usage(db, package, offset=0, limit=50):
    """Group declared version ranges by service. Lock files can select another version."""
    if not re.fullmatch(r"(?:pypi|maven|gomod):[^@\s]+|npm:@?[^@\s]+", package):
        raise ValueError("Use a package node such as npm:@shop/sdk")
    catalog = Catalog(db)
    versions = {}
    for path, dst in db.execute(
        "SELECT path,dst FROM edges WHERE rel='requests_version' AND dst>=? AND dst<?",
        (package + "@", package + "A"),
    ):
        versions.setdefault(path, set()).add(dst[len(package) + 1 :])
    rows = {}
    for path, line in db.execute(
        "SELECT path,min(line) FROM edges WHERE rel='depends_on' AND dst=? GROUP BY path", (package,)
    ):
        owners, _ = catalog.owners(path)
        for version in sorted(versions.get(path, {None}), key=str):
            rows[path, version] = {
                "service": catalog.service(path),
                "version": version,
                "owners": owners,
                "path": path,
                "line": line,
            }
    ordered = sorted(rows.values(), key=lambda row: (str(row["version"]), row["service"], row["path"]))
    counts = defaultdict(set)
    for row in ordered:
        counts[row["version"] or "(unspecified)"].add(catalog.root(row["path"]))
    providers = db.execute(
        "SELECT path FROM edges WHERE src=? AND rel='provided_by' ORDER BY path LIMIT 5", (package,)
    )
    return {
        "package": package,
        "total": len(ordered),
        "services_by_version": {version: len(roots) for version, roots in sorted(counts.items())},
        "provided_by": [path for (path,) in providers],
        "usage": ordered[offset : offset + limit],
        "next_offset": offset + limit if offset + limit < len(ordered) else None,
        "scope": "Direct declarations in visible manifests. Transitive and locked versions are not evaluated.",
    }


def file_info(db, catalog, path, digest, error):
    owners, source = catalog.owners(path)
    return {
        "path": path,
        "service": catalog.service(path),
        "owners": owners,
        "owner_source": source,
        "error": error,
        "digest": digest,
        **test_info(db, path),
        "source_available": bool(db.execute("SELECT 1 FROM chunks WHERE path=? LIMIT 1", (path,)).fetchone()),
        "unresolved": db.execute(
            "SELECT count(*) FROM edges WHERE path=? AND dst GLOB 'unresolved:*'", (path,)
        ).fetchone()[0],
    }


def list_files(db, query=None, folder=None, status="all", offset=0, limit=50):
    """Page over visible indexed paths, including files without graph edges."""
    filters = ["path NOT GLOB '@*'"]
    values = []
    if folder == ".":
        filters.append("instr(path,'/')=0")
    elif folder:
        prefix = folder.rstrip("/")
        filters.append("path>=? AND path<?")
        values.extend((prefix + "/", prefix + "0"))
    if query:
        filters.append("instr(lower(path),lower(?))>0")
        values.append(query)
    if status == "errors":
        filters.append("error IS NOT NULL")
    elif status == "unresolved":
        filters.append("path IN (SELECT path FROM edges WHERE dst GLOB 'unresolved:*')")
    where = " AND ".join(filters)
    sql = "SELECT path,digest,error FROM files WHERE " + where + " ORDER BY path"
    if status in ("tests", "test_support"):
        annotated = java_tests(db)
        total = 0
        rows = []
        for row in db.execute(sql, values):
            test = is_test(row[0], annotated)
            matches = test if status == "tests" else not test and is_support(row[0])
            if matches:
                if offset <= total < offset + limit:
                    rows.append(row)
                total += 1
    else:
        total = db.execute("SELECT count(*) FROM files WHERE " + where, values).fetchone()[0]
        rows = db.execute(sql + " LIMIT ? OFFSET ?", (*values, limit, offset)).fetchall()
    catalog = Catalog(db)
    return {
        "files": [file_info(db, catalog, *row) for row in rows],
        "total": total,
        "next_offset": offset + limit if offset + limit < total else None,
        "scope": "Visible indexed files only. Use impact_summary with a path or file_at with its digest.",
    }


def list_services(db, query=None, offset=0, limit=50):
    """Show inferred identity and conflicts so an operator can correct the registry."""
    catalog = Catalog(db)
    rows = {}
    for (path,) in db.execute("SELECT path FROM files WHERE path NOT GLOB '@*'"):
        root = catalog.root(path)
        row = rows.setdefault(
            root,
            {"service": catalog.service(path), "root": root, "files": 0, "owners": set(), "source": None},
        )
        row["files"] += 1
        owners, source = catalog.owners(path)
        row["owners"].update(owners)
        row["source"] = row["source"] or source
    names = defaultdict(set)
    for row in rows.values():
        names[row["service"].lower()].add(row["root"])
    selected = sorted(
        (row for row in rows.values() if not query or query.lower() in row["service"].lower()),
        key=lambda row: (row["service"], row["root"]),
    )
    page = []
    for row in selected[offset : offset + limit]:
        entry = catalog.declared_paths.get(row["root"], {})
        page.append(
            {
                "service": row["service"],
                "root": row["root"],
                "files": row["files"],
                "owners": sorted(row["owners"]),
                "owner_source": row["source"],
                "declared": bool(entry),
                "hosts": entry.get("hosts", []),
                "kafka_cluster": entry.get("kafka_cluster"),
                "environment": entry.get("environment"),
            }
        )
    return {
        "services": page,
        "total": len(selected),
        "unowned": sum(not row["owners"] for row in selected),
        "ambiguous_names": sorted(n for n, roots in names.items() if len(roots) > 1)[:50],
        "next_offset": offset + limit if offset + limit < len(selected) else None,
        "scope": "Visible files only. Declare ambiguous services in depvoyage.services.json.",
    }
