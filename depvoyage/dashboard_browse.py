"""Faceted, read-only dashboard views over a single index snapshot."""

import re
from collections import Counter, defaultdict
from pathlib import PurePosixPath

from depvoyage import context, insights, packages
from depvoyage.services import Catalog
from depvoyage.test_selection import CODE, is_support, is_test, java_tests

LANGUAGES = {
    ".py": "Python",
    ".java": "Java",
    ".go": "Go",
    ".kt": "Kotlin",
    ".js": "JavaScript",
    ".jsx": "JavaScript",
    ".mjs": "JavaScript",
    ".cjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".sql": "SQL",
    ".graphql": "GraphQL",
    ".gql": "GraphQL",
    ".proto": "Protobuf",
    ".avsc": "Avro",
}
MANIFESTS = packages.MANIFESTS | {"go.mod"}


def role(path, test, support):
    if path.endswith(CODE):
        return "Test" if test else "Test support" if support else "Code"
    if PurePosixPath(path).name in MANIFESTS:
        return "Manifest"
    if path.endswith((".proto", ".graphql", ".gql", ".avsc", ".sql")):
        return "Schema"
    if path.endswith((".md", ".txt", ".rst")):
        return "Docs"
    return "Config & metadata"


def records(db, catalog):
    tests = java_tests(db)
    for path, digest, error in db.execute(
        "SELECT path,digest,error FROM files WHERE path NOT GLOB '@*' ORDER BY path"
    ):
        suffix = PurePosixPath(path).suffix
        owners, source = catalog.owners(path)
        test = is_test(path, tests)
        support = not test and is_support(path)
        yield dict(
            path=path,
            digest=digest,
            error=error,
            test=test,
            test_support=support,
            role=role(path, test, support),
            language=LANGUAGES.get(suffix, suffix or "Other"),
            code=path.endswith(CODE),
            root=catalog.root(path),
            service=catalog.component_name(path),
            owners=owners,
            owner_source=source,
        )


def coverage(db, catalog=None):
    catalog = catalog or Catalog(db)
    groups = {}
    languages, names, missing = Counter(), defaultdict(list), Counter()
    for f in records(db, catalog):
        root = f["root"]
        if root not in groups:
            groups[root] = dict(
                service=f["service"],
                root=root,
                code=0,
                tests=0,
                unowned=0,
                errors=0,
                files=0,
                owners=set(),
                sources=set(),
            )
            names[f["service"].casefold()].append(root)
        g = groups[root]
        g["files"] += 1
        g["owners"].update(f["owners"])
        if f["owner_source"]:
            g["sources"].add(f["owner_source"])
        g["errors"] += bool(f["error"])
        languages[f["language"]] += 1
        if "missing parser" in (f["error"] or ""):
            missing[f["language"]] += 1
        if f["code"]:
            g["code"] += 1
            g["tests"] += f["test"]
            g["unowned"] += not f["owners"]
    for g in groups.values():
        g["owners"] = sorted(g["owners"])
        g["owner_source"] = ", ".join(sorted(g.pop("sources")))
    return dict(
        edge_count=db.execute("SELECT count(*) FROM edges").fetchone()[0],
        languages=languages,
        missing=missing,
        groups=list(groups.values()),
        conflicts={k: v for k, v in names.items() if len(v) > 1},
        **{k: sum(g[k] for g in groups.values()) for k in ("code", "tests", "unowned")},
    )


def matches(f, filters):
    folder = filters.get("folder", "").rstrip("/")
    return (
        all(not filters.get(k) or filters[k] == f[k] for k in ("role", "language", "service"))
        and (not filters.get("owner") or filters["owner"] in f["owners"])
        and (not folder or ("/" not in f["path"] if folder == "." else f["path"].startswith(folder + "/")))
        and filters.get("path", "").casefold() in f["path"].casefold()
        and (filters.get("tests") != "exclude" or not f["test"])
    )


def facets(files):
    return dict(
        owners=sorted({o for f in files for o in f["owners"]}),
        services=sorted({f["service"] for f in files}),
        roles=sorted({f["role"] for f in files}),
        languages=sorted({f["language"] for f in files}),
        folders=sorted({f["path"].rpartition("/")[0] or "." for f in files}),
    )


def file_list(db, files, filters, offset, section, changed):
    history = insights.activity(db)
    gaps = dict(db.execute("SELECT path,total FROM call_gaps JOIN files USING(path)"))
    unresolved = dict(
        db.execute("SELECT path,count(*) FROM edges WHERE dst GLOB 'unresolved:*' GROUP BY path")
    )
    sources = {p for (p,) in db.execute("SELECT DISTINCT path FROM chunks")}
    tests = {f["root"] for f in files if f["test"]}
    flags = {}
    if section in ("health", "debt"):
        limits = [int(filters.get(k) or default) for k, default in (("lines", 60), ("blocks", 10))]
        if min(limits) < 1:
            raise ValueError("Use positive maintenance thresholds.")
        flags = insights.maintenance(
            db, {f["path"]: (f["digest"], f["error"]) for f in files}, java_tests(db), *limits
        )
        # A difference in declaration text is a review lead, not a version conflict.
        declarations = defaultdict(lambda: defaultdict(list))
        for path, node, line in db.execute(
            "SELECT path,dst,line FROM edges WHERE rel='requests_version' ORDER BY path,line"
        ):
            name, _, version = node.rpartition("@")
            declarations[name][version].append((path, line))
        for name, versions in declarations.items():
            if len(versions) > 1:
                for sites in versions.values():
                    for path, line in sites:
                        flags[path].append(
                            dict(
                                kind="drift", line=line, reason=f"{name} has {len(versions)} declared ranges"
                            )
                        )
    counts = Counter()
    rows = []
    ignored = set(filters.get("ignored", "").splitlines())
    for f in files:
        path = f["path"]
        n, date = history.get(path, (0, None))
        issues = [] if path in ignored else flags.get(path, [])
        hot = n >= 2 and any(i["kind"] == "complexity" for i in issues)
        gap = n and f["code"] and f["root"] not in tests
        f.update(
            commits=n,
            last_change=date,
            compiler_gaps=gaps.get(path, 0),
            unresolved=unresolved.get(path, 0) + gaps.get(path, 0),
            source_available=path in sources,
            findings=issues,
            hotspot=hot,
            test_gap=bool(gap),
        )
        statuses = dict(
            errors=f["error"] is not None,
            tests=f["test"],
            test_support=f["test_support"],
            unresolved=bool(f["unresolved"]),
            unowned=f["code"] and not f["owners"],
            maintenance=bool(issues),
            drift=any(i["kind"] == "drift" for i in issues),
            hotspot=hot,
            test_gap=bool(gap),
            history=bool(n),
            source=f["source_available"],
            metadata=not f["source_available"],
            changed=path in changed,
        )
        f["statuses"] = [k for k, v in statuses.items() if v]
        counts.update(f["statuses"])
        if section == "debt" and not issues or section == "changes" and not n:
            continue
        if section == "health" and not (f["code"] or f["error"] or f["unresolved"] or issues):
            continue
        if filters.get("status", "all") not in ("", "all", *f["statuses"]):
            continue
        if filters.get("since") and (date or "") < filters["since"]:
            continue
        if matches(f, filters) and filters.get("query", "").casefold() in path.casefold():
            rows.append(f)
    sort = filters.get("sort") or ("history" if section == "changes" else "risk" if section else "code")
    rows.sort(
        key=lambda f: (
            {
                "code": (not f["code"],),
                "path": (),
                "service": (f["service"],),
                "owner": (f["owners"],),
                "history": (-f["commits"],),
                "recent": (-(int((f["last_change"] or "0").replace("-", ""))),),
                "risk": (
                    not f["error"],
                    -f["unresolved"],
                    not f["hotspot"],
                    -len(f["findings"]),
                    not f["test_gap"],
                    bool(f["owners"]),
                    -f["commits"],
                ),
            }.get(sort, ())
            + (f["path"],)
        )
    )
    return dict(
        **insights.page(rows, offset, 20 if section else 25),
        counts=counts,
        files=len(files),
        history_start=db.execute("SELECT min(at) FROM history").fetchone()[0],
    )


def symbols(db, files, filters, offset, links):
    by_path = {f["path"]: f for f in files if matches(f, filters)}

    def normalize(s):
        return re.sub(r"[\W_]", "", s.casefold())

    query = normalize(filters.get("query", ""))
    items, kinds = [], set()
    for path, start, end, kind, name in db.execute(
        "SELECT path,start,end,kind,name FROM regions WHERE name!=''"
    ):
        kinds.add(kind)
        if path not in by_path or filters.get("kind") and kind != filters["kind"]:
            continue
        token = normalize(name)
        initials = normalize("".join(re.findall(r"(?:^|_)[a-z]|[A-Z]", name)))
        if query in token or query and query == initials:
            items.append(
                dict(
                    path=path,
                    line=start,
                    end=end,
                    kind=kind,
                    name=name,
                    rank=0 if token == query else 1 if token.startswith(query) else 2,
                )
            )
    items.sort(key=lambda s: (s["rank"], s["name"].casefold(), s["path"], s["line"]))
    result = insights.page(items, offset, 25)
    result["kinds"] = sorted(kinds)
    retained = context.active(db)
    for s in result["items"]:
        s.update(by_path[s["path"]])
        s["candidates"] = context.symbol_nodes(db, s["path"], s["line"], s["end"], s["name"])
        row = db.execute(
            "SELECT body FROM excerpts WHERE path=? AND line=?", (s["path"], s["line"])
        ).fetchone()
        s["header"] = row[0][:200] if row and row[0] else ""
        if retained and s["code"]:
            chunk = db.execute(
                """SELECT start,body FROM chunks JOIN code_search ON id=code_search.rowid
                WHERE path=? AND start<=? ORDER BY start DESC LIMIT 1""",
                (s["path"], s["line"]),
            ).fetchone()
            if chunk:
                start, body = chunk
                lines = body.split("\n")[s["line"] - start : s["line"] - start + 6]
                s["header"] = next((line.strip()[:200] for line in lines if s["name"] in line), s["header"])
    nodes = {node for i in result["items"] for node in i["candidates"]}
    if nodes:
        incoming, outgoing = Counter(), Counter()
        marks = ",".join("?" for _ in nodes)
        for a, b in db.execute(
            f"""SELECT src,dst FROM ({links}) WHERE
               (rel LIKE '%calls%' OR rel='py_receiver') AND (src IN ({marks}) OR dst IN ({marks}))""",
            [*nodes, *nodes],
        ):
            if a in nodes:
                outgoing[a] += 1
            if b in nodes:
                incoming[b] += 1
        for s in result["items"]:
            s.update(
                incoming=sum(incoming[n] for n in s["candidates"]),
                outgoing=sum(outgoing[n] for n in s["candidates"]),
            )
    return result


def connections(db, files, filters, offset, links):
    scope = {f["path"]: f for f in files}
    where, params = [], []
    if any(filters.get(k) for k in ("service", "owner", "tests", "folder", "language", "role")):
        allowed = {p for p, f in scope.items() if matches(f, filters)}
        db.create_function("in_scope", 1, lambda p: int(p in allowed))
        where.append("in_scope(path)")
    for field, sql in (
        ("query", "instr(lower(src||' '||rel||' '||dst||' '||path),lower(?))"),
        ("relation", "rel=?"),
        ("type", "substr(dst,1,instr(dst,':')-1)=?"),
        ("source", "substr(src,1,instr(src,':')-1)=?"),
        ("focus", "? IN (src,dst)"),
    ):
        if filters.get(field):
            where.append(sql)
            params.append(filters[field])
    sql = f" FROM ({links}) WHERE " + (" AND ".join(where) or "1")
    total = db.execute("SELECT count(*)" + sql, params).fetchone()[0]
    order = "rel,src" if filters.get("sort") == "relation" else "rel IN ('flows_to','controls','returns_to')"
    cursor = db.execute(
        f"""SELECT src source,rel relation,dst target,path,line,body,digest
        FROM (SELECT * {sql} ORDER BY {order},path,line,src,rel,dst LIMIT 200 OFFSET ?)
        LEFT JOIN excerpts USING(path,line) LEFT JOIN files USING(path) ORDER BY {order},path,line,src,rel,dst""",
        [*params, offset],
    )
    rows = [dict(zip([col[0] for col in cursor.description], r)) for r in cursor]
    for e in rows:
        f = scope.get(e["path"], {})
        e.update(service=f.get("service"), owners=f.get("owners", []), test=f.get("test", False))
    kinds = list(
        db.execute(f"""SELECT DISTINCT rel,substr(src,1,instr(src,':')-1),
                            substr(dst,1,instr(dst,':')-1) FROM ({links})""")
    )
    return dict(
        items=rows,
        total=total,
        next_offset=offset + 200 if offset + 200 < total else None,
        relations=sorted({r[0] for r in kinds}),
        sources=sorted({r[1] for r in kinds}),
        targets=sorted({r[2] for r in kinds}),
    )


def browse(db, links, view, filters=None, offset=0, section="", changed=()):
    filters = filters or {}
    if (
        not isinstance(filters, dict)
        or not all(isinstance(v, str) for v in filters.values())
        or type(offset) is not int
        or offset < 0
    ):
        raise ValueError("Invalid dashboard filters.")
    if section not in ("", "health", "changes", "debt"):
        raise ValueError("Unknown report section.")
    files = list(records(db, Catalog(db)))
    if view == "links":
        result = connections(db, files, filters, offset, links)
    elif view == "symbols":
        result = symbols(db, files, filters, offset, links)
    elif view in ("health", "files"):
        result = file_list(db, files, filters, offset, section, changed)
    else:
        raise ValueError("Unknown view.")
    return dict(result, **facets(files))
