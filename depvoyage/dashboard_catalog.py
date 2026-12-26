"""Browse API operations and messaging evidence in one dashboard snapshot."""

import json
from functools import lru_cache

from pathlib import PurePosixPath

from depvoyage import context, graph
from depvoyage.dashboard_browse import LANGUAGES, facets, matches
from depvoyage.relations import OBSERVATIONS
from depvoyage.services import Catalog
from depvoyage.staging import owner
from depvoyage.test_selection import is_support, is_test, java_tests
from depvoyage.worktrees import load

PAGE_SIZE = 25
CITATIONS = 12
METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", "CONNECT", "ANY")
SECTIONS = {
    "exposed": {
        "handles": "Handler",
        "http_handler": "Handler",
        "spring_handler": "Handler",
        "go_http_handler": "Handler",
        "defines_operation": "OpenAPI contract",
        "resolves_field": "GraphQL field",
    },
    "outbound": {
        "http_client": "Caller",
        "go_http_client": "Caller",
        "feign_calls": "Caller",
        "webclient_calls": "Caller",
        "ts_http": "Caller",
        "java_http": "Caller",
        "uses_operation": "GraphQL caller",
    },
    "topics": {
        "publishes": "Publisher",
        "consumes": "Consumer",
        "declared_publish": "Declared publisher",
        "declared_consume": "Declared consumer",
        "observed_publish": "Observed publisher",
        "observed_consume": "Observed consumer",
    },
    "rpc": {
        "declares_rpc": "Protobuf contract",
        "grpc_handler": "Handler",
        "grpc_go_handler": "Handler",
        "grpc_calls": "Caller",
    },
    "schemas": {"declares_avro": "Avro record", "declares_field": "Field"},
}
SOURCE_CONTRACT = {
    "http_handler",
    "spring_handler",
    "go_http_handler",
    "defines_operation",
    "grpc_handler",
    "grpc_go_handler",
    "declares_field",
}


def display(kind, path, source, relation, target):
    node = source if relation in SOURCE_CONTRACT else target
    prefix, _, name = node.partition(":")
    if not name:
        name = node
    method = relation[6:].upper() if relation.startswith("calls_") else ""
    if prefix == "unresolved":
        name = "Unresolved route" if kind == "exposed" else "Unresolved destination"
    elif prefix == "config":
        name = "Config · " + name
    elif prefix == "contract-route":
        name = name.removeprefix(path + "#")
    if prefix in {"route", "scoped-route", "contract-route", "http", "service-http"}:
        verb, _, address = name.partition(" ")
        if verb in METHODS and address:
            method, name = verb, address
        if prefix == "scoped-route":
            name = name.removeprefix(path + " ")
    if prefix in {"avro", "proto", "schema"}:
        name = name.removeprefix(path + ".").removeprefix(path + "#")
    return method if method in METHODS else "", name


class Scopes:
    def __init__(self, db):
        meta = dict(
            db.execute("SELECT key,value FROM metadata WHERE key IN ('checkout_stats','root_checkout')")
        )
        self.checkouts = set(json.loads(meta.get("checkout_stats", "{}")))
        self.checkouts.update(
            prefix.rstrip("/") or "." for (prefix,) in db.execute("SELECT prefix FROM revisions")
        )
        if self.checkouts:
            active = {group["active"]: name for name, group in load(db).items()}
            self.label = "Repository"
            self.labels = {p: active.get(p, p) for p in self.checkouts}
            if "." in self.labels:
                self.labels["."] = meta.get("root_checkout") or "Root checkout"
            else:
                self.labels[""] = "Files outside Git repositories"
        else:
            self.label = "Source folder"
            self.labels = dict(
                db.execute("""
                SELECT DISTINCT CASE WHEN instr(path,'/') THEN substr(path,1,instr(path,'/')-1) ELSE '.' END,
                       CASE WHEN instr(path,'/') THEN substr(path,1,instr(path,'/')-1) ELSE 'Root files' END
                FROM files WHERE path NOT GLOB '@*'
            """)
            )

    def for_path(self, path):
        if self.checkouts:
            return owner(path, self.checkouts) or ""
        folder, sep, _ = path.partition("/")
        return folder if sep else "."


def entries(db, kind, scopes, *, scope_filter=None):
    roles = SECTIONS[kind]
    relations = list(roles)
    if kind == "outbound":
        relations.extend("calls_" + method.lower() for method in METHODS if method != "ANY")
        relations.append("calls_http")
    marks = ",".join("?" * len(relations))
    path_filter = ""
    params = relations
    if scope_filter not in (None, ".", ""):
        # The path index can narrow a checkout before we exclude nested repos.
        path_filter = "AND e.path>=? AND e.path<?"
        params = [*relations, scope_filter + "/", scope_filter + "0"]
    annotated = java_tests(db)
    catalog = Catalog(db)
    topic_setting = lru_cache(maxsize=4096)(context.visible_topic)

    @lru_cache(maxsize=4096)
    def file_scope(path):
        scope = scopes.for_path(path)
        entry = catalog.entry(path) or {}
        section = catalog.root(path).rstrip("/")
        cluster = entry.get("kafka_cluster") or ""
        environment = entry.get("environment") or ""
        owners, provenance = catalog.owners(path)
        suffix = PurePosixPath(path).suffix
        return (
            scope,
            section,
            cluster,
            environment,
            dict(
                test=is_test(path, annotated) or is_support(path),
                service=catalog.component_name(path),
                owners=owners,
                owner_source=provenance,
                language=LANGUAGES.get(suffix, suffix or "Other"),
            ),
        )

    # Derived HTTP links can repeat the raw handler or call at the same source
    # location. Prefer the route or literal URL, and use a resolved link in place
    # of an unresolved call when the index has one.
    for path, source, relation, target, line, digest in db.execute(
        f"""SELECT DISTINCT e.path,e.src,e.rel,e.dst,e.line,f.digest
            FROM edges e JOIN files f ON f.path=e.path
            WHERE e.rel IN ({marks}) {path_filter}
              AND NOT (e.rel IN ('http_handler','spring_handler') AND EXISTS (
                SELECT 1 FROM edges r WHERE r.path=e.path AND r.line=e.line AND r.src=e.dst
                  AND r.rel='handles' AND r.dst NOT GLOB 'unresolved:*'
              ))
              AND NOT (e.rel='http_client' AND EXISTS (
                SELECT 1 FROM edges r WHERE r.path=e.path AND r.line=e.line AND r.src=e.src
                  AND r.rel GLOB 'calls_*' AND r.dst GLOB 'url:*'
              ))
              AND NOT (e.rel GLOB 'calls_*' AND (e.dst GLOB 'unresolved:*' OR e.dst GLOB 'config:*')
                AND EXISTS (SELECT 1 FROM edges r WHERE r.path=e.path AND r.line=e.line AND r.src=e.src
                             AND r.rel='http_client'))
            ORDER BY e.path,e.line,e.rel,e.src,e.dst""",
        params,
    ):
        scope, section, cluster, environment, details = file_scope(path)
        if kind == "topics":
            if target.startswith("config:") and (setting := topic_setting(db, target)):
                target = setting[0]
            if relation.startswith(("observed_", "declared_")):
                cluster = target.removeprefix("topic:").rpartition("/")[0]
                details = dict(details, service=source.removeprefix("service:"))
                if relation in OBSERVATIONS:
                    excerpt = graph.get_evidence(db, path, line, digest)["untrusted_excerpt"]
                    environment = json.loads(excerpt)["environment"]
        method, name = display(kind, path, source, relation, target)
        role = roles.get(relation, "Caller")
        if kind == "topics" and source.startswith("asyncapi:"):
            role = "AsyncAPI " + role.lower()
        symbol = target if relation in SOURCE_CONTRACT else source
        # Keep schemas with the file that declared them. Independent services
        # can expose the same method and path in one checkout.
        group = {"exposed": (scope, section), "schemas": (scope, path), "topics": (cluster, environment)}.get(
            kind, ("", "")
        )
        node = source if relation in SOURCE_CONTRACT else target
        yield (
            (*group, name, method),
            {
                "path": path,
                "line": line,
                "digest": digest,
                "scope": scope,
                **details,
                "unresolved": node.startswith(("config:", "unresolved:")),
                "role": role,
                "symbol": (symbol.partition(":")[2] or symbol).removeprefix(path + "."),
                "search": " ".join(
                    (
                        path,
                        source,
                        relation,
                        target,
                        role,
                        scopes.labels.get(scope, ""),
                        details["service"],
                        *details["owners"],
                        details["language"],
                        cluster,
                        environment,
                    )
                ),
            },
        )


def groups(
    db,
    kind,
    scopes,
    *,
    query="",
    scope=None,
    method="",
    tests=False,
    unresolved=False,
    filters=None,
    options=None,
    export=False,
):
    tokens = query.lower().split()
    result = {}
    for key, evidence in entries(db, kind, scopes, scope_filter=scope):
        group_scope, section, name, verb = key
        if options is not None:
            options.setdefault((evidence["path"], evidence["role"]), evidence)
        if not export and (
            (filters and not matches(evidence, filters))
            or (unresolved and not evidence["unresolved"])
            or (evidence["test"] and not tests)
            or (scope is not None and evidence["scope"] != scope)
            or (method and verb != method)
            or (
                tokens and not all(token in f"{verb} {name} {evidence['search']}".lower() for token in tokens)
            )
        ):
            continue
        if key not in result:
            title = (section or scopes.labels.get(group_scope, "")) if kind == "exposed" else ""
            if kind == "topics" and (group_scope or section):
                title = f"Cluster {group_scope or 'unspecified'} · {section or 'environment unspecified'}"
            result[key] = {
                "name": name,
                "method": verb,
                "section": title,
                "total": 0,
                "evidence": [],
            }
        row = result[key]
        row["total"] += 1
        if export or len(row["evidence"]) < CITATIONS:
            if not export:
                del evidence["search"]
            row["evidence"].append(evidence)
    return [
        result[key]
        for key in sorted(result, key=lambda key: (key[1].lower(), key[0], key[2].lower(), key[3], key))
    ]


def browse(
    db, kind="exposed", query="", scope=None, method="", tests=False, unresolved=False, offset=0, filters=None
):
    if (
        not isinstance(kind, str)
        or kind not in SECTIONS
        or not isinstance(query, str)
        or len(query) > 250
        or (scope is not None and not isinstance(scope, str))
        or method not in ("", *METHODS)
        or type(tests) is not bool
        or type(unresolved) is not bool
        or (
            filters is not None
            and (
                not isinstance(filters, dict)
                or not all(
                    k in ("service", "language", "owner", "role") and isinstance(v, str)
                    for k, v in filters.items()
                )
            )
        )
        or type(offset) is not int
        or offset < 0
    ):
        raise ValueError("Choose a catalog category and valid filters.")
    scopes = Scopes(db)
    options = {}
    page = groups(
        db,
        kind,
        scopes,
        query=query,
        scope=scope,
        method=method,
        tests=tests,
        unresolved=unresolved,
        filters=filters,
        options=options,
    )
    return {
        "facets": facets(options.values()),
        "scope_label": scopes.label,
        "scopes": sorted(scopes.labels.items()),
        "methods": METHODS,
        "items": page[offset : offset + PAGE_SIZE],
        "total": len(page),
        "next_offset": offset + PAGE_SIZE if offset + PAGE_SIZE < len(page) else None,
    }


def demo_snapshot(db):
    scopes = Scopes(db)
    return {
        "scope_label": scopes.label,
        "scopes": sorted(scopes.labels.items()),
        "methods": METHODS,
        "page_size": PAGE_SIZE,
        "citations": CITATIONS,
        "sections": {kind: groups(db, kind, scopes, export=True) for kind in SECTIONS},
    }
