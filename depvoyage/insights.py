"""Read-only workspace views. All aggregates start from the caller's visible files."""

from collections import Counter, defaultdict
from datetime import datetime, timezone
from itertools import islice

from depvoyage import context
from depvoyage.services import Catalog
from depvoyage.test_selection import CODE, cochanges, is_support, is_test, java_tests


def page(items, offset, limit):
    return dict(
        items=items[offset : offset + limit],
        total=len(items),
        next_offset=offset + limit if offset + limit < len(items) else None,
    )


def list_symbols(db, query=None, path=None, offset=0, limit=25):
    """Browse partial names, preserving the individual declaration locations."""
    where = ["name!=''"]
    values = []
    if query:
        where.append("instr(lower(name),lower(?))>0")
        values.append(query)
    if path:
        where.append("path=?")
        values.append(path)
    sql = " FROM regions JOIN files USING(path) WHERE " + " AND ".join(where)
    rows = db.execute(
        "SELECT path,start,end,kind,name,digest"
        + sql
        + " ORDER BY name COLLATE NOCASE,path,start,end LIMIT ? OFFSET ?",
        (*values, limit + 1, offset),
    ).fetchall()
    items = []
    for file, start, end, kind, name, digest in rows[:limit]:
        candidates = context.symbol_nodes(db, file, start, end, name)
        items.append(
            dict(path=file, line=start, end=end, kind=kind, name=name, digest=digest, candidates=candidates)
        )
    return dict(
        items=items,
        next_offset=offset + limit if len(rows) > limit else None,
        scope="Named regions in visible files. Use expand_node on a candidate to inspect callers and callees.",
    )


def activity(db):
    return {
        p: (count, datetime.fromtimestamp(at, timezone.utc).date().isoformat())
        for p, count, at in db.execute(
            "SELECT path,count(DISTINCT commit_id),max(at) FROM history GROUP BY path"
        )
    }


def companions(db, path, limit=5):
    """Other visible files changed alongside this one on at least two occasions."""
    return [dict(path=p, digest=d, commits=n) for p, d, n in islice(cochanges(db, [path]), limit)]


def maintenance(db, files, annotated):
    """Use inspectable thresholds, no opaque score or claims about reachability."""
    flags = defaultdict(list)
    copies = defaultdict(list)
    for path, (digest, error) in files.items():
        if digest and not error and path.endswith(CODE) and not is_test(path, annotated):
            copies[digest].append(path)
    spans = set()
    for path, start, end, name, branches in db.execute("""
        SELECT r.path,r.start,r.end,r.name,
          (SELECT count(*) FROM regions b WHERE b.path=r.path AND b.start BETWEEN r.start AND r.end
           AND b.kind IN ('if','loop','try')) FROM regions r
        WHERE r.kind IN ('function','method') ORDER BY r.path,r.start"""):
        if path not in files or is_test(path, annotated):
            continue
        lines = end - start + 1
        if lines >= 5:
            spans.add(path)
        if lines >= 60 or branches >= 10:
            flags[path].append(
                dict(
                    kind="complexity",
                    line=start,
                    reason=f"{name or 'Function'} spans {lines} lines with {branches} control blocks",
                )
            )
    for group in copies.values():
        if len(group) > 1 and group[0] in spans:
            for path in group:
                peer = group[0] if path != group[0] else group[1]
                flags[path].append(dict(kind="duplicate", line=1, reason="Identical source to " + peer))
    # A private Python helper is a review candidate only. Exclude decorators
    # and dunders, and require no recorded incoming call or import.
    for path, name, line in db.execute("""
        SELECT DISTINCT r.path,r.name,r.start FROM regions r
        JOIN bindings b ON b.path=r.path AND b.line=r.start AND b.node='python:'||r.path||'.'||r.name
        WHERE r.kind='function' AND r.name GLOB '_[^_]*' AND b.role='definition'
          AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.dst=b.node OR (e.src=b.node AND e.rel='handles'))
          AND NOT EXISTS (SELECT 1 FROM bindings d JOIN bindings c ON d.symbol=c.symbol
            WHERE d.node=b.node AND d.role IN ('definition','alias_definition','package_definition')
            AND c.role IN ('py_calls','imports_symbol'))
        ORDER BY r.path,r.start"""):
        if path in files and not is_test(path, annotated):
            flags[path].append(dict(kind="unreferenced", line=line, reason=f"No indexed caller for {name}"))
    return flags


def health(db, section, query, offset, limit):
    files = {
        p: (d, e) for p, d, e in db.execute("SELECT path,digest,error FROM files WHERE path NOT GLOB '@*'")
    }
    catalog = Catalog(db)
    changes = activity(db)
    unresolved = dict(
        db.execute("SELECT path,count(*) FROM edges WHERE dst GLOB 'unresolved:*' GROUP BY path")
    )
    annotated = java_tests(db)
    flags = maintenance(db, files, annotated) if section in ("health", "debt") else {}
    counts = Counter(
        files=len(files), parsed=0, owned=0, tests=0, history=0, unresolved_files=0, debt_files=0
    )
    items = []
    for path, (digest, error) in files.items():
        owners, _ = catalog.owners(path)
        test = is_test(path, annotated)
        support = not test and is_support(path)
        n, date = changes.get(path, (0, None))
        issues = flags.get(path, [])
        gaps = unresolved.get(path, 0)
        counts.update(
            parsed=int(not error),
            owned=int(bool(owners)),
            tests=int(test),
            test_support=int(support),
            history=int(bool(n)),
            unresolved_files=int(bool(gaps)),
            debt_files=int(bool(issues)),
        )
        if section == "changes" and not n or section == "debt" and not issues:
            continue
        if query and query.casefold() not in path.casefold():
            continue
        items.append(
            dict(
                path=path,
                digest=digest,
                service=catalog.service(path),
                owners=owners,
                error=error,
                test=test,
                test_support=support,
                commits=n,
                last_change=date,
                unresolved=gaps,
                findings=issues[:5],
                more_findings=max(0, len(issues) - 5),
            )
        )
    if section == "changes":
        items.sort(key=lambda i: (-i["commits"], i["path"]))
    else:
        items.sort(
            key=lambda i: (not i["error"], -i["unresolved"], -len(i["findings"]), -i["commits"], i["path"])
        )
    if section == "changes":
        counts.pop("debt_files", None)
    return dict(
        **page(items, offset, limit),
        counts=dict(counts),
        scope="Visible indexed files. History samples up to 200 recent non-merge commits and 20 per file. "
        "Test names and maintenance signals are review leads, not coverage or proof of dead code.",
    )


def workspace_report(db, section="health", query=None, offset=0, limit=20):
    if section in ("architecture", "folders", "guide"):
        return architecture(db, section, query, offset, limit)
    return health(db, section, query, offset, limit)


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


def endpoints(db, catalog):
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

    return providers, consumers


def architecture(db, section, query, offset, limit):
    """Group by service, or by source folder for a single-service checkout."""
    catalog = Catalog(db)
    paths = {
        p: d for p, d in db.execute("SELECT path,digest FROM files WHERE path NOT GLOB '@*' ORDER BY path")
    }
    annotated = java_tests(db)
    roots = {p: catalog.root(p) for p in paths}
    folders = section == "folders" or (section == "architecture" and len(set(roots.values())) == 1)
    units = {}

    def unit(path):
        root = roots[path]
        return path.rpartition("/")[0] or "." if folders else root

    for path, digest in paths.items():
        key = unit(path)
        item = units.setdefault(
            key,
            dict(
                name=key if folders else catalog.service(path),
                root=key,
                path=path,
                digest=digest,
                files=0,
                tests=0,
                owners=set(),
                dependencies={},
                dependents=set(),
                contracts=[],
            ),
        )
        if (
            path.endswith(CODE)
            and not is_test(path, annotated)
            and (not item["path"].endswith(CODE) or is_test(item["path"], annotated))
        ):
            item.update(path=path, digest=digest)
        item["owners"].update(catalog.owners(path)[0])
        item["files"] += 1
        item["tests"] += int(is_test(path, annotated))

    def link(a, b, contract):
        if a != b and a in units and b in units:
            units[a]["dependencies"].setdefault(b, contract)
            units[b]["dependents"].add(a)

    if not folders:
        providers, consumers = endpoints(db, catalog)
        for contract in sorted(providers.keys() & consumers.keys()):
            for a in consumers[contract]:
                for b in providers[contract]:
                    link(a, b, contract)

    # Collapse repeated references before joining. A busy caller can reference
    # the same symbol hundreds of times, but only one file pair is needed.
    for source, target in db.execute("""
        WITH callers AS (
            SELECT DISTINCT path,symbol FROM bindings
            WHERE role IN ('py_calls','py_receiver','imports_symbol')
        ), definitions AS (
            SELECT DISTINCT path,symbol,role='package_definition' AS package FROM bindings
            WHERE role IN ('definition','alias_definition','package_definition')
        )
        SELECT DISTINCT c.path,d.path FROM callers c JOIN definitions d ON d.symbol=c.symbol
        WHERE c.path!=d.path AND (NOT d.package OR
        substr(d.path,1,instr(d.path,'/'))!=substr(c.path,1,instr(c.path,'/'))) ORDER BY 1,2"""):
        if source in paths and target in paths:
            link(unit(source), unit(target), source + " → " + target)
    for path, dst in db.execute("""SELECT DISTINCT path,dst FROM edges WHERE
        rel IN ('java_calls','go_calls','ts_calls','calls') ORDER BY path,dst"""):
        target = dst.partition(":")[2]
        while path in paths and "." in target:
            target = target.rpartition(".")[0]
            if target in paths:
                link(unit(path), unit(target), path + " → " + target)
                break
    for p, rel, dst, line in db.execute("""SELECT path,rel,dst,line FROM edges WHERE rel IN
        ('handles','consumes','publishes','declares_rpc','defines_operation','reads_table','writes_table')
        ORDER BY path,line,dst"""):
        if p in paths:
            item = units[unit(p)]
            if len(item["contracts"]) < 12:
                item["contracts"].append(dict(path=p, digest=paths[p], line=line, relation=rel, target=dst))

    # Weakly connected components include isolated units.
    clusters = 0
    for start in sorted(units):
        if "cluster" in units[start]:
            continue
        clusters += 1
        pending = [start]
        members = set()
        while pending:
            k = pending.pop()
            if k in members:
                continue
            members.add(k)
            pending.extend(units[k]["dependencies"])
            pending.extend(units[k]["dependents"])
        for k in members:
            units[k].update(cluster=clusters, cluster_size=len(members))

    links = {k: v["dependencies"] for k, v in units.items()}
    items = []
    for key, item in units.items():
        item["owners"] = sorted(item["owners"])
        deps = item["dependencies"]
        callers = item["dependents"]
        item["outgoing"] = len(deps)
        item["incoming"] = len(callers)
        item["dependencies"] = [
            dict(root=k, name=units[k]["name"], via=deps[k], mutual=k in callers) for k in sorted(deps)[:30]
        ]
        item["dependents"] = [
            dict(root=k, name=units[k]["name"], via=links[k][key]) for k in sorted(callers)[:30]
        ]
        if not query or query.casefold() in (key + " " + item["name"]).casefold():
            items.append(item)
    items.sort(key=lambda i: (i["root"] != query, -i["incoming"], -i["outgoing"], i["name"], i["root"]))
    result = page(items, offset, limit)
    result.update(
        clusters=clusters,
        level="folder" if folders else "service",
        links=sum(i["outgoing"] for i in units.values()),
        scope="Visible direct links. Up to 30 neighbors per direction and 12 example contracts per unit.",
    )
    if section == "guide":
        stamp = db.execute("SELECT value FROM metadata WHERE key='refreshed_at'").fetchone()
        lines = [
            "# Workspace guide",
            "",
            "Indexed " + (stamp[0] if stamp else "at an unknown time"),
            "",
            result["scope"],
            "",
        ]
        lines.extend([f"Showing {len(result['items'])} of {result['total']} matches at offset {offset}.", ""])
        for i in result["items"]:
            lines.extend(
                [
                    "## " + inline(i["name"]),
                    "",
                    f"{i['files']} indexed files, {i['tests']} candidate test files.",
                    "Owners: " + (", ".join(map(inline, i["owners"])) or "Unassigned"),
                    "Entry point for review: " + inline(i["path"]),
                    "",
                ]
            )
            for caller in i["dependents"]:
                lines.append("- Used by " + inline(caller["name"]) + " via " + inline(caller["via"]))
            for dep in i["dependencies"]:
                lines.append("- Uses " + inline(dep["name"]) + " via " + inline(dep["via"]))
            for c in i["contracts"]:
                lines.append(
                    f"- {c['relation']} {inline(c['target'])} at " + inline(f"{c['path']}:{c['line']}")
                )
            lines.append("")
        result["markdown"] = "\n".join(lines)
    return result


def inline(value):
    """Quote indexed values in the generated Markdown, including hostile headings."""
    return "`" + (" ".join(value.replace("`", "'").split()) or ".") + "`"
