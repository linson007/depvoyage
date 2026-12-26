"""Faceted, read-only dashboard views over a single index snapshot."""

import re
import sqlite3
import threading
from collections import Counter, defaultdict
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from dataclasses import field as dataclass_field
from functools import lru_cache
from pathlib import PurePosixPath

from depvoyage import context, insights, packages
from depvoyage.services import Catalog
from depvoyage.test_selection import CANDIDATE_SQL, CODE, is_support, is_test, java_tests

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


class Reader:
    """One private dashboard connection. Never shared with scoped or writable callers."""

    def __init__(self):
        self.lock = threading.Lock()
        self.db = self.identity = self.version = None
        self.cache = {}

    def close(self):
        with self.lock:
            if self.db is not None:
                self.db.close()
                self.db = None
            self.cache.clear()

    @contextmanager
    def snapshot(self, path):
        # SQLite data_version is comparable only on the same connection. Acquire
        # the read snapshot first and drop derived rows on every external commit.
        with self.lock:
            stat = path.stat()
            identity = path, stat.st_dev, stat.st_ino, stat.st_ctime_ns
            if self.db is None or self.identity != identity:
                if self.db is not None:
                    self.db.close()
                    self.db = None
                self.db = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, check_same_thread=False)
                self.identity, self.version = identity, None
            try:
                self.db.execute("BEGIN")
                self.db.execute("SELECT 1 FROM files LIMIT 1").fetchone()
                version = self.db.execute("PRAGMA data_version").fetchone()[0]
                if version != self.version:
                    self.cache.clear()
                    self.version = version
                yield self.db, self.cache
            finally:
                self.db.rollback()


@dataclass(frozen=True)
class Inventory:
    """Only identical visible inputs may share derived results. No connections or source text."""

    rows: tuple
    tests: frozenset
    catalog: Catalog = dataclass_field(compare=False)
    rules: tuple = dataclass_field(hash=False)

    @classmethod
    def read(cls, db, catalog):
        rows = tuple(db.execute("SELECT path,digest,error FROM files WHERE path NOT GLOB '@*' ORDER BY path"))
        rules = (
            catalog.checkout,
            catalog.roots,
            catalog.applications,
            catalog.declared_paths,
            catalog.rules,
            catalog.catalog,
        )
        return cls(rows, frozenset(java_tests(db)), catalog, rules)


def records(db, catalog):
    return iter(_inventory(Inventory.read(db, catalog))[0])


def _records(inputs):
    catalog, tests = inputs.catalog, inputs.tests
    for path, digest, error in inputs.rows:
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
    _, result, _ = _inventory(Inventory.read(db, catalog or Catalog(db)))
    return dict(deepcopy(result), edge_count=db.execute("SELECT count(*) FROM edges").fetchone()[0])


@lru_cache(maxsize=1)
def _inventory(inputs):
    files = list(_records(inputs))
    groups = {}
    languages, names, missing = Counter(), defaultdict(list), Counter()
    for f in files:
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
    result = dict(
        languages=languages,
        missing=missing,
        groups=list(groups.values()),
        conflicts={k: v for k, v in names.items() if len(v) > 1},
        **{k: sum(g[k] for g in groups.values()) for k in ("code", "tests", "unowned")},
    )
    return files, result, facets(files)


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


@lru_cache(maxsize=1)
def _file_page_data(inputs, history, gaps, unresolved, sources):
    """Precompute statuses and the default ordering once per distinct visible inventory."""
    files = _inventory(inputs)[0]
    rows, counts = decorate(files, dict(history), dict(gaps), dict(unresolved), set(sources), {}, (), ())
    rows.sort(key=lambda f: not f["code"])
    return rows, counts


def file_rows(db, inputs, filters, section, changed):
    files = _inventory(inputs)[0]
    history = insights.activity(db)
    gaps = dict(db.execute("SELECT path,total FROM call_gaps JOIN files USING(path)"))
    unresolved = dict(
        db.execute("SELECT path,count(*) FROM edges WHERE dst GLOB 'unresolved:*' GROUP BY path")
    )
    sources = tuple(p for (p,) in db.execute("SELECT DISTINCT path FROM chunks"))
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
    if not section and not changed:
        candidates, counts = _file_page_data(
            inputs, tuple(history.items()), tuple(gaps.items()), tuple(unresolved.items()), sources
        )
    else:
        ignored = set(filters.get("ignored", "").splitlines())
        candidates, counts = decorate(files, history, gaps, unresolved, set(sources), flags, ignored, changed)
    return candidates, counts, db.execute("SELECT min(at) FROM history").fetchone()[0]


def file_list(db, inputs, filters, offset, section, changed, cache):
    if section or changed:
        candidates, counts, first = file_rows(db, inputs, filters, section, changed)
    else:
        if "file_rows" not in cache:
            cache["file_rows"] = file_rows(db, inputs, filters, section, changed)
        candidates, counts, first = cache["file_rows"]
    # Keep only the most recent ordering for one private read snapshot.
    # Live Git status and maintenance sections have additional inputs.
    key = frozenset(filters.items()) if filters and not section and not changed else None
    if key and cache.get("filter_key") == key:
        rows = cache["filtered_rows"]
    else:
        rows = filter_rows(candidates, filters, section, changed)
        if key:
            cache.update(filter_key=key, filtered_rows=rows)
    return dict(
        **insights.page(rows, offset, 20 if section else 25),
        counts=counts,
        files=len(inputs.rows),
        history_start=first,
    )


def filter_rows(candidates, filters, section, changed):
    query = filters.get("query", "").casefold()
    status = filters.get("status", "all")
    since = filters.get("since")
    narrowed = any(
        filters.get(k) for k in ("role", "language", "service", "owner", "folder", "path", "tests")
    )
    if not (query or narrowed or section or since or status not in ("", "all")):
        rows = candidates
    else:
        rows = []
        for f in candidates:
            if query and query not in f["path"].casefold():
                continue
            if section == "debt" and not f["findings"] or section == "changes" and not f["commits"]:
                continue
            if section == "health" and not (f["code"] or f["error"] or f["unresolved"] or f["findings"]):
                continue
            if status not in ("", "all") and status not in f["statuses"]:
                continue
            if since and (f["last_change"] or "") < since:
                continue
            if not narrowed or matches(f, filters):
                rows.append(f)
    sort = filters.get("sort") or ("history" if section == "changes" else "risk" if section else "code")
    sort_keys = {
        "code": lambda f: not f["code"],
        "service": lambda f: f["service"],
        "owner": lambda f: f["owners"],
        "history": lambda f: -f["commits"],
        "recent": lambda f: -int((f["last_change"] or "0").replace("-", "")),
        "risk": lambda f: (
            not f["error"],
            -f["unresolved"],
            not f["hotspot"],
            -len(f["findings"]),
            not f["test_gap"],
            bool(f["owners"]),
            -f["commits"],
        ),
    }
    if sort != "code" or section or changed:
        key = sort_keys.get(sort, lambda f: ())
        rows = sorted(rows, key=lambda f: (key(f), f["path"]))
    return rows


def decorate(files, history, gaps, unresolved, sources, flags, ignored, changed, *, test_roots=None):
    counts = Counter()
    rows = []
    tests = test_roots if test_roots is not None else {f["root"] for f in files if f["test"]}
    for f in files:
        path = f["path"]
        n, date = history.get(path, (0, None))
        issues = [] if path in ignored else flags.get(path, [])
        hot = n >= 2 and any(i["kind"] == "complexity" for i in issues)
        gap = n and f["code"] and f["root"] not in tests
        f = dict(
            f,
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
        rows.append(f)
    return rows, counts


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


def quick_files(db, filters, offset, cache):
    """Page the common path search. Defer global facets and risk sorting until requested."""
    query = filters.get("query", "").casefold()
    folder = filters.get("folder", "").rstrip("/")
    key = (query, folder, filters.get("sort"), offset)
    if cache.get("quick_key") == key:
        return deepcopy(cache["quick_page"])
    catalog = Catalog(db)
    db.create_function("path_matches", 2, lambda p, q: int(q in p.casefold()))
    db.create_function("code_path", 1, lambda p: int(p.endswith(CODE)))
    where = " FROM files WHERE path NOT GLOB '@*'"
    count = db.execute("SELECT count(*)" + where).fetchone()[0]
    params = []
    if folder == ".":
        where += " AND instr(path,'/')=0"
    elif folder:
        # A literal prefix range also handles folders containing glob characters.
        where += " AND path>=? AND path<?"
        params.extend((folder + "/", folder + "0"))
    if query:
        where += " AND path_matches(path,?)"
        params.append(query)
    total = db.execute("SELECT count(*)" + where, params).fetchone()[0] if folder or query else count
    order = "path" if filters.get("sort") == "path" else "code_path(path) DESC,path"
    rows = tuple(
        db.execute(
            "SELECT path,digest,error" + where + " ORDER BY " + order + " LIMIT 25 OFFSET ?",
            [*params, offset],
        )
    )
    tests = java_tests(db)
    files = list(_records(Inventory(rows, frozenset(tests), catalog, ())))
    test_roots = {catalog.root(p) for p in tests}
    for (path,) in db.execute("SELECT path FROM files WHERE " + CANDIDATE_SQL + " AND path NOT GLOB '@*'"):
        if is_test(path, tests):
            test_roots.add(catalog.root(path))
    paths = [r[0] for r in rows]
    marks = ",".join("?" for _ in paths) or "NULL"

    def selected(sql):
        return db.execute(sql.format(marks), paths)

    history = {
        p: (n, date)
        for p, n, date in selected(
            "SELECT path,count(DISTINCT commit_id),date(max(at),'unixepoch') FROM history WHERE path IN ({}) GROUP BY path"
        )
    }
    gaps = dict(selected("SELECT path,total FROM call_gaps WHERE path IN ({})"))
    unresolved = dict(
        selected(
            "SELECT path,count(*) FROM edges WHERE dst GLOB 'unresolved:*' AND path IN ({}) GROUP BY path"
        )
    )
    sources = {p for (p,) in selected("SELECT DISTINCT path FROM chunks WHERE path IN ({})")}
    items, _ = decorate(files, history, gaps, unresolved, sources, {}, (), (), test_roots=test_roots)
    page = dict(
        items=items,
        total=total,
        next_offset=offset + 25 if offset + 25 < total else None,
        files=count,
        counts=None,
        deferred=True,
        history_start=db.execute("SELECT min(at) FROM history").fetchone()[0],
        **facets([]),
    )
    cache.update(quick_key=key, quick_page=page)
    return deepcopy(page)


def browse(db, links, view, filters=None, offset=0, section="", changed=(), *, cache=None):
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
    if cache is None:
        cache = {}
    if (
        view == "files"
        and not section
        and not changed
        and set(filters) <= {"query", "sort", "folder"}
        and filters.get("sort") in (None, "", "path", "code")
        and "inventory" not in cache
        and db.execute("SELECT 1 FROM files LIMIT 1 OFFSET 5000").fetchone()
    ):
        return quick_files(db, filters, offset, cache)
    if "inventory" not in cache:
        inputs = Inventory.read(db, Catalog(db))
        cache["inventory"] = inputs, _inventory(inputs)
    inputs, (files, _, options) = cache["inventory"]
    if view == "links":
        result = connections(db, files, filters, offset, links)
    elif view == "symbols":
        result = symbols(db, files, filters, offset, links)
    elif view in ("health", "files"):
        result = file_list(db, inputs, filters, offset, section, changed, cache)
    else:
        raise ValueError("Unknown view.")
    return deepcopy(dict(result, **options))
