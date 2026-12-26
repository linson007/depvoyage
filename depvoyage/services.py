"""Map source paths, network names and owners onto services.

An operator-reviewed ``depvoyage.services.json`` takes precedence over application
names, checkout folders, Kubernetes services and module directories, in that order.
"""

import json
import re
from collections import defaultdict
from functools import lru_cache
from pathlib import PurePosixPath
from urllib.parse import urlsplit

from depvoyage.json_util import unique

FILE = "depvoyage.services.json"
CATALOG = {"catalog-info.yaml", "catalog-info.yml"}
NAME = re.compile(r"[A-Za-z0-9][\w.-]{0,127}")
HOST = re.compile(r"[a-z0-9][a-z0-9.-]{0,252}")
DECLARED, NAMED, FOLDER, CLUSTER, MODULE = range(5)


def line_of(source, value):
    offset = source.find(json.dumps(value))
    return source.count("\n", 0, offset) + 1 if offset >= 0 else 1


def declarations(path, source, ports):
    """Validate the whole registry before accepting any entry."""
    document = json.loads(source, object_pairs_hook=unique)
    if (
        not isinstance(document, dict)
        or set(document) != {"services"}
        or not isinstance(document["services"], list)
    ):
        raise ValueError("Expected a services list")
    allowed = {"name", "path", "hosts", "gateway", "owner", "kafka_cluster", "database", "environment"}
    names = set()
    rows = []
    for item in document["services"]:
        if not isinstance(item, dict) or not {"name", "path"} <= set(item) <= allowed:
            raise ValueError("Each service needs name and path")
        name, folder = item["name"], item["path"]
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in names:
            raise ValueError("Expected unique service names")
        names.add(name)
        parts = PurePosixPath(folder).parts if isinstance(folder, str) else ("..",)
        if ".." in parts or folder.startswith("/"):
            raise ValueError("Service paths stay below the registry folder")
        hosts = item.get("hosts", [])
        if not isinstance(hosts, list) or any(not isinstance(h, str) or not HOST.fullmatch(h) for h in hosts):
            raise ValueError("Expected lowercase host names")
        gateway = item.get("gateway", [])
        if not isinstance(gateway, list) or any(
            not isinstance(g, dict)
            or not {"host", "prefix"} <= set(g) <= {"host", "prefix", "strip"}
            or not isinstance(g["host"], str)
            or not HOST.fullmatch(g["host"])
            or not isinstance(g["prefix"], str)
            or not g["prefix"].startswith("/")
            or type(g.get("strip", False)) is not bool
            for g in gateway
        ):
            raise ValueError("Expected gateway host and prefix")
        for key in ("kafka_cluster", "database", "environment"):
            if key in item and (not isinstance(item[key], str) or not NAME.fullmatch(item[key])):
                raise ValueError("Invalid " + key)
        owner = item.get("owner")
        if owner is not None and (not isinstance(owner, str) or not re.fullmatch(r"team:\S.{0,120}", owner)):
            raise ValueError("Expected owner as team:name")
        base = PurePosixPath(path).parent / folder
        row = dict(item, path="" if str(base) == "." else str(base) + "/")
        rows.append((json.dumps(row, sort_keys=True), "svc_declared", name, line_of(source, name)))
    ports.extend(rows)
    return []


def codeowners(path, source, ports):
    for number, line in enumerate(source.split("\n"), 1):
        fields = re.sub(r"(?<!\\)#.*", "", line).split()
        if fields and not fields[0].startswith(("[", "^[", "!")):
            ports.append((fields[0], "svc_codeowner", " ".join(fields[1:]), number))
    return []


def backstage(path, source, ports):
    import yaml

    def get(node, *keys):
        for key in keys:
            if not isinstance(node, yaml.MappingNode):
                return None
            node = next((v for k, v in node.value if getattr(k, "value", None) == key), None)
        return node

    try:
        documents = list(yaml.compose_all(source, Loader=yaml.BaseLoader))
    except yaml.YAMLError as exc:
        raise ValueError("Malformed catalog YAML") from exc
    for document in documents:
        if getattr(get(document, "kind"), "value", None) != "Component":
            continue
        name = get(document, "metadata", "name")
        owner = get(document, "spec", "owner")
        if isinstance(name, yaml.ScalarNode) and NAME.fullmatch(name.value):
            team = ""
            if isinstance(owner, yaml.ScalarNode) and owner.value:
                team = "team:" + owner.value.rpartition("/")[2].removeprefix("group:")
            ports.append((name.value, "svc_catalog", team, name.start_mark.line + 1))
    return []


@lru_cache(maxsize=4096)
def pattern(rule):
    """Compile the CODEOWNERS subset of gitignore patterns."""
    body = rule.strip("/")
    expression = ""
    i = 0
    while i < len(body):
        if body.startswith("**/", i):
            expression += "(?:.*/)?"
            i += 3
        elif body.startswith("**", i):
            expression += ".*"
            i += 2
        else:
            char = body[i]
            if char == "\\" and i + 1 < len(body):
                i += 1
                char = re.escape(body[i])
            else:
                char = {"*": "[^/]*", "?": "[^/]"}.get(char, re.escape(char))
            expression += char
            i += 1
    # A trailing /* covers direct children only. Other matches include a whole folder.
    tail = "/.*" if rule.endswith("/") else "" if body.endswith("/*") else "(?:/.*)?"
    anchored = "/" in rule.rstrip("/")
    return re.compile(("" if anchored else "(?:.*/)?") + expression + tail)


def workload(host):
    """Reduce an explicit cluster-local name to its Kubernetes service."""
    host = host.lower().rstrip(".")
    match = re.fullmatch(r"([a-z0-9-]+)\.[a-z0-9-]+\.svc(?:\.[a-z0-9.-]+)?", host)
    return match[1] if match else host


class Catalog:
    """Service lookups over one visible snapshot."""

    def __init__(self, db):
        checkout = db.execute("SELECT value FROM metadata WHERE key='root_checkout'").fetchone()
        self.checkout = checkout[0] if checkout else ""
        self.declared = []
        self.applications = {}
        self.catalog = {}
        self.rules = defaultdict(list)
        self.owner_sites = defaultdict(list)
        self.cluster = defaultdict(set)
        roots = set()
        for path, symbol, role, node, line in db.execute(
            "SELECT path,symbol,role,node,line FROM bindings WHERE role GLOB 'svc_*' AND role IN "
            "('svc_declared','svc_module','svc_catalog','svc_codeowner') ORDER BY path,line"
        ):
            folder = path.rpartition("/")[0]
            prefix = folder + "/" if folder else ""
            if role == "svc_declared":
                self.declared.append(json.loads(symbol))
                self.owner_sites[role, self.declared[-1]["path"]].append((path, line))
            elif role == "svc_module":
                roots.add(prefix)
            elif role == "svc_catalog":
                roots.add(prefix)
                self.catalog.setdefault(prefix, set()).add((symbol, node))
                if node:
                    self.owner_sites[role, prefix].append((path, line))
            else:
                base = re.sub(r"(?:^|(?<=/))(?:\.github|\.gitlab|docs)/$", "", prefix)
                self.rules[base].append((symbol, node.split(), path, line))
        names = defaultdict(set)
        for path, value in db.execute("SELECT path,dst FROM edges WHERE rel='application_name'"):
            prefix = path.rpartition("src/main/resources/")[0]
            if not prefix and "/" in path and not path.startswith("src/main/resources/"):
                prefix = path.rpartition("/")[0] + "/"
            names[prefix].add(value.removeprefix("service:"))
        self.applications = {p: next(iter(v)) for p, v in names.items() if len(v) == 1}
        self.roots = {p for p in roots | set(self.applications) if p}
        if self.checkout:
            # Ordinary source folders belong to the root checkout. Nested Git
            # checkouts and explicit module boundaries still stand on their own.
            stats = db.execute("SELECT value FROM metadata WHERE key='checkout_stats'").fetchone()
            self.roots.update(p + "/" for p in json.loads(stats[0]) if p != ".")
        self.declared_paths = {row["path"]: row for row in self.declared}
        self.cached = {}
        for node, path in db.execute("SELECT node,path FROM bindings WHERE role='deploy_selector'"):
            self.cluster[node.rpartition("/")[2]].add(self.module(path))

    def module(self, path):
        """Find the closest module prefix, retaining the checkout for loose files."""
        folder = path.rpartition("/")[0]
        if folder in self.cached:
            return self.cached[folder]
        prefix = folder + "/" if folder else ""
        java = re.match(
            r"(.*?)(?:^|(?<=/))src/(?:main|test|integrationTest|intTest|functionalTest|it|testFixtures)/"
            r"(?:java|kotlin|resources)/",
            prefix,
        )
        result = "" if java and not java[1] else None
        while prefix:
            if prefix in self.declared_paths or prefix in self.roots or (java and prefix == java[1]):
                result = prefix
                break
            prefix = prefix[:-1].rpartition("/")[0]
            prefix = prefix + "/" if prefix else ""
        if result is None:
            result = folder.partition("/")[0] + "/" if folder and not self.checkout else ""
        self.cached[folder] = result
        return result

    @staticmethod
    def ancestors(path):
        folder = path if path.endswith("/") else path.rpartition("/")[0] + ("/" if "/" in path else "")
        while folder:
            yield folder
            folder = folder[:-1].rpartition("/")[0]
            if folder:
                folder += "/"
        yield ""

    def entry(self, path):
        """The most specific declaration wins."""
        if self.declared_paths:
            for folder in self.ancestors(path):
                if folder in self.declared_paths:
                    return self.declared_paths[folder]
        return None

    def root(self, path):
        """Return the prefix that identifies one service."""
        entry = self.entry(path)
        return entry["path"] if entry else self.module(path)

    def service(self, path):
        if row := self.entry(path):
            return row["name"]
        prefix = self.module(path)
        if prefix in self.applications:
            return self.applications[prefix]
        named = self.catalog.get(prefix, ())
        if len(named) == 1:
            return next(iter(named))[0]
        if prefix:
            return prefix.rstrip("/").rpartition("/")[2]
        if self.checkout:
            return self.checkout
        return "(root)" if "/" in path else PurePosixPath(path).stem

    def component_name(self, path):
        """Keep loose root files together in dashboard views grouped by root."""
        if (
            "/" not in path
            and not self.checkout
            and "" not in self.declared_paths
            and "" not in self.applications
            and len(self.catalog.get("", ())) != 1
        ):
            return "Project root"
        return self.service(path)

    def owners(self, path, sites=None):
        """Return owners with the kind of record that named them."""
        row = self.entry(path)
        if row and row.get("owner"):
            if sites is not None:
                sites.extend(self.owner_sites["svc_declared", row["path"]])
            return [row["owner"]], "registry"
        # The last matching rule in the closest file wins, including an empty owner list.
        for base in self.ancestors(path) if self.rules else ():
            for rule, owners, source, line in reversed(self.rules.get(base, ())):
                if pattern(rule).fullmatch(path[len(base) :]):
                    if owners:
                        if sites is not None:
                            sites.append((source, line))
                        return ["team:" + o.lstrip("@") for o in owners], "codeowners"
                    break
        teams = sorted({team for _, team in self.catalog.get(self.module(path), ()) if team})
        if teams and sites is not None:
            sites.extend(self.owner_sites["svc_catalog", self.module(path)])
        return (teams, "backstage") if teams else ([], None)

    def claims(self, aliases=None):
        """Index every network name with its evidence level and source prefix."""
        result = defaultdict(lambda: defaultdict(set))
        for row in self.declared:
            for host in {row["name"].lower(), *row.get("hosts", ())}:
                result[host][DECLARED].add(row["path"])
        for prefix, name in self.applications.items():
            result[name.lower()][NAMED].add(prefix)
        for prefix, rows in self.catalog.items():
            for name, _ in rows if len(rows) == 1 else ():
                result[name.lower()][NAMED].add(prefix)
        for name, prefixes in self.cluster.items():
            result[name][CLUSTER].update(prefixes)
        return result

    def gateway(self, host, path):
        """Apply the longest reviewed public route."""
        best = None
        for row in self.declared:
            for route in row.get("gateway", ()):
                prefix = route["prefix"].rstrip("/")
                if route["host"] == host and (path == prefix or path.startswith(prefix + "/") or not prefix):
                    if best is None or len(prefix) > best[0]:
                        best = len(prefix), row, (path[len(prefix) :] or "/") if route.get("strip") else path
        return best[1:] if best else None


def settings(db):
    """Expose configured URLs and constants for deferred expressions."""
    configured = defaultdict(set)
    for path, line, node, target in db.execute(
        "SELECT path,line,src,dst FROM edges WHERE rel='resolves_to' AND src GLOB 'config:*'"
    ):
        configured[node].add((path, line, target))
    environment = defaultdict(list)
    constants = defaultdict(set)
    for path, line, symbol, role, node in db.execute(
        "SELECT path,line,symbol,role,node FROM bindings WHERE role GLOB 'svc_*' AND role IN ('svc_env','svc_const')"
    ):
        if role == "svc_env":
            name, owner = json.loads(symbol)
            environment[relaxed(name)].append((path, line, owner, node))
        else:
            constants[symbol].add((path, line, node))
            constants[symbol.rpartition(".")[2]].add((path, line, node))
    return configured, environment, constants


def relaxed(name):
    return re.sub(r"[^a-z0-9]", "", name.lower())


def only(values):
    values = set(values)
    return next(iter(values)) if len(values) == 1 else None


def normalize(target):
    """Staging and production overrides often differ only by namespace."""
    if not target.startswith("url:"):
        return target
    try:
        url = urlsplit(target[4:])
        port = f":{url.port}" if url.port else ""
    except ValueError:
        return target
    return "url:" + url._replace(netloc=workload(url.hostname or "") + port).geturl()


def reference(catalog, facts, path, key, kind, sites=None):
    """Resolve one key from the closest unambiguous declaration. Otherwise abstain."""
    from depvoyage.extractors import config

    def select(rows):
        if sites is not None:
            sites.update((p, n) for p, n, _ in rows)
        return only(value for _, _, value in rows)

    configured, environment, constants = facts
    if key.startswith("@"):
        name = key[1:]
        rows = constants.get(name) or constants.get(".".join(name.split(".")[-2:]), ())
        wanted = [(p, n, v) for p, n, v in rows if v.startswith(kind + ":")]
        module, repo = catalog.module(path), path.partition("/")[0] + "/"
        for scope in (module, repo, ""):
            values = [row for row in wanted if row[0].startswith(scope)]
            if values:
                return select(values)
        return None
    if exact := configured.get(config(path, key)):
        value = select(exact)
        return value if value and value.startswith(kind + ":") else None
    rows = [row for row in environment.get(relaxed(key), ()) if row[3].startswith(kind + ":")]
    module, service = catalog.module(path), catalog.service(path)
    for choose in (
        lambda row: row[2] == service,
        lambda row: row[0].startswith(module),
    ):
        values = [(p, n, normalize(v)) for p, n, owner, v in rows if choose((p, n, owner, v))]
        if values:
            return select(values)
    return None


def discard(db, path, src, rel, target, line):
    db.execute(
        "DELETE FROM edges WHERE path=? AND src=? AND rel=? AND line=? AND dst=?",
        (path, src, rel, line, target),
    )
    if not db.execute(
        "SELECT 1 FROM edges WHERE path=? AND (src=? OR dst=?) LIMIT 1", (path, target, target)
    ).fetchone():
        db.execute("DELETE FROM words WHERE path=? AND node=?", (path, target))
        db.execute("DELETE FROM concepts WHERE path=? AND node=?", (path, target))


def replace_target(db, path, src, rel, line, old, new):
    """Move one edge, keeping search terms in step with the graph."""
    from depvoyage.engine import store_edge

    if old != new:
        discard(db, path, src, rel, old, line)
        store_edge(db, path, src, rel, new, line)


def resolve_topics(db):
    """Resolve cross-file topic constants, then separate declared broker clusters."""
    rows = db.execute(
        "SELECT path,symbol,node,line FROM bindings WHERE role='svc_topic' ORDER BY path,line"
    ).fetchall()
    scoped = db.execute("SELECT 1 FROM edges WHERE dst GLOB 'topic:*/*' LIMIT 1").fetchone()
    catalog = Catalog(db)
    clusters = any("kafka_cluster" in row for row in catalog.declared)

    def qualify(path, raw):
        cluster = (catalog.entry(path) or {}).get("kafka_cluster")
        return f"topic:{cluster}/{raw}" if cluster else "topic:" + raw

    # Remember derived targets so a refresh can replace them without reparsing.
    for path, symbol, scope, line in db.execute(
        "SELECT path,symbol,node,line FROM bindings WHERE role='svc_derived'"
    ).fetchall():
        discard(db, path, scope, *json.loads(symbol), line)
    db.execute("DELETE FROM bindings WHERE role='svc_derived'")
    if rows:
        from depvoyage.engine import store_edge

        facts = settings(db)
        expected = defaultdict(set)
        for path, symbol, scope, line in rows:
            relation, key, default = json.loads(symbol)
            sites = set()
            target = reference(catalog, facts, path, key, "topic", sites)
            if target is None and not sites and default and re.fullmatch(r"[\w.-]+", default):
                target = "topic:" + default
            missing = f"unresolved:{scope}:{line}"
            discard(db, path, scope, relation, missing, line)
            target = qualify(path, target.removeprefix("topic:").rpartition("/")[2]) if target else missing
            expected[path, scope, relation, line].add(target)
        for (path, scope, relation, line), targets in expected.items():
            for target in sorted(targets):
                store_edge(db, path, scope, relation, target, line)
                db.execute(
                    "INSERT INTO bindings VALUES(?,?,?,?,?)",
                    (path, json.dumps([relation, target]), "svc_derived", scope, line),
                )
    # A table name means nothing outside its database. Share one only by declaration.
    for path, src, rel, dst, line in db.execute(
        "SELECT path,src,rel,dst,line FROM edges WHERE dst GLOB 'table:*' "
        "AND rel IN ('defines_table','reads_table','writes_table')"
    ).fetchall():
        database = (catalog.entry(path) or {}).get("database") or "~" + catalog.root(path)
        raw = dst.removeprefix("table:").rpartition("/")[2]
        replace_target(db, path, src, rel, line, dst, f"table:{database.rstrip('/')}/{raw}")
    if not (scoped or clusters):
        return
    for path, src, rel, dst, line in db.execute(
        "SELECT path,src,rel,dst,line FROM edges WHERE dst GLOB 'topic:*' "
        "AND rel IN ('publishes','consumes','resolves_to')"
    ).fetchall():
        raw = dst.removeprefix("topic:").rpartition("/")[2]
        replace_target(db, path, src, rel, line, dst, qualify(path, raw))
