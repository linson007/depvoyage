"""Join Spring WebClient defaults to service names and controller mappings."""

import json
import re
from collections import defaultdict
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from depvoyage.languages import field, string, text

HOST = re.compile(r"[a-z][a-z0-9-]*")


def yaml_scalars(source, profile):
    """Read scalar paths in default and simple on-profile YAML documents only."""
    import yaml

    def flatten(node, prefix="", depth=0):
        if depth > 16 or not isinstance(node, yaml.MappingNode):
            return
        if id(node) in visited:
            raise ValueError("Repeated YAML mapping")
        visited.add(id(node))
        for key, value in node.value:
            if not isinstance(key, yaml.ScalarNode):
                continue
            name = prefix + key.value
            if isinstance(value, yaml.ScalarNode):
                yield name, (value.value, value.start_mark.line + 1)
            else:
                yield from flatten(value, name + ".", depth + 1)

    values = {}
    try:
        for doc in yaml.compose_all(source, Loader=yaml.BaseLoader):
            visited = set()
            fields = dict(flatten(doc))
            selector = fields.get("spring.config.activate.on-profile", fields.get("spring.profiles"))
            if selector and selector[0] != profile:
                continue
            values.update(fields)
    except yaml.YAMLError as exc:
        raise ValueError("Invalid application YAML") from exc
    return values


def application(path, source, profile=None):
    from depvoyage.extractors import config, configured, destination, setting

    for key, (value, line) in yaml_scalars(source, profile).items():
        if key == "server.servlet.context-path" and re.fullmatch(r"/[\w./-]*", value):
            yield config(path, key), "context_path", value, line
        if key == "spring.application.name" and HOST.fullmatch(value):
            yield "spring:" + path, "application_name", "service:" + value, line
        elif profile and key == "spring.application.name":
            yield "spring:" + path, "unresolved_application", f"unresolved:{path}:{line}", line
        kind = setting(key) if re.fullmatch(r"[\w.-]+", key) else None
        if kind and (target := destination(path, kind, configured(value))):
            yield config(path, key), "resolves_to", target, line
        elif kind and profile:
            yield config(path, key), "resolves_to", f"unresolved:{path}:{line}", line


def shared_context(path, source, profile):
    """Keep only servlet prefix evidence from a conventional native Config Server tree."""
    service = Path(path).stem
    selected = bool(profile and service.endswith("-" + profile))
    if selected:
        service = service[: -len(profile) - 1]
    key = "server.servlet.context-path"
    if path.endswith(".properties"):
        settings = {}
        for n, line in enumerate(source.split("\n"), 1):
            match = re.fullmatch(r"\s*server\.servlet\.context-path\s*[:=]\s*(.*?)\s*", line)
            if match:
                settings[key] = match[1], n
    else:
        settings = yaml_scalars(source, profile)
    if key in settings and HOST.fullmatch(service):
        value, line = settings[key]
        target = "context:" + value if re.fullmatch(r"/[\w./-]*", value) else f"unresolved:{path}:{line}"
        yield "service:" + service, "cloud_profile_context" if selected else "cloud_context", target, line


class Mount(NamedTuple):
    prefix: str
    sites: tuple


def mounts(db):
    """A name must identify exactly one application and one matching context file.

    Keep local declarations intact. Only service-qualified joins use a remote prefix.
    A null mount blocks the join when the selected settings disagree or are unresolved.
    """
    remote = defaultdict(list)
    for path, name, rel, target, line in db.execute(
        "SELECT path,src,rel,dst,line FROM edges WHERE rel IN ('cloud_context','cloud_profile_context')"
    ):
        remote[name].append((path, line, rel, target))
    if not remote:
        return {}
    apps = defaultdict(lambda: defaultdict(list))
    identities = defaultdict(set)
    local = defaultdict(set)
    for path, rel, dst, line in db.execute(
        "SELECT path,rel,dst,line FROM edges WHERE rel IN ('application_name','context_path')"
    ):
        module, sep, _ = path.rpartition("src/main/resources/")
        if sep:
            if rel == "application_name":
                apps[dst][module].append((path, line))
                identities[module].add(dst)
            else:
                local[module].add(dst)
    result = {}
    independent_publishers = db.execute("SELECT value FROM metadata WHERE key='mode'").fetchone() == ("hub",)
    for name, options in remote.items():
        for module, names in apps[name].items():
            # In a shared graph a publisher cannot mount another repository's controllers.
            own = [
                r
                for r in options
                if not independent_publishers or r[0].partition("/")[0] == module.partition("/")[0]
            ]
            if not own:
                continue
            selected = [r for r in own if r[2] == "cloud_profile_context"] or own
            if len(apps[name]) != 1 or len(identities[module]) != 1 or len(selected) != 1:
                result[module] = None
                continue
            path, line, _, target = selected[0]
            prefix = target.removeprefix("context:")
            if not target.startswith("context:") or (local[module] and local[module] != {prefix}):
                result[module] = None
                continue
            result[module] = Mount("" if local[module] else prefix.rstrip("/"), ((path, line), min(names)))
    return result


def record_mount(db, path, key, mount, role="spring_proof"):
    """Derived bindings are rebuilt locally, including on replicas."""
    db.executemany(
        "INSERT INTO bindings VALUES(?,?,?,?,?)",
        ((path, config, role, key, line) for config, line in mount.sites),
    )


def proof(db, path, key, relation):
    return [
        dict(path=site, line=line, digest=digest)
        for site, line, digest in db.execute(
            """SELECT DISTINCT b.symbol,b.line,f.digest FROM bindings b JOIN files f ON f.path=b.symbol
               WHERE b.path=? AND b.node=? AND b.role=?
               ORDER BY b.symbol,b.line""",
            (path, key, "spring_proof" if relation == "spring_handler" else "spring_client_proof"),
        )
    ]


def endpoint(verb, host, route):
    path = re.sub(r"\{[A-Za-z_]\w*\}", "{}", route)
    if not re.fullmatch(r"/[\w./{}-]*", path) or "{" in path.replace("{}", ""):
        return None
    return f"service-http:{verb} {host}{path}"


def client_target(path, scope, verb, value, line, ports):
    """Keep the key for deferred lookup, and service-qualify an explicit URL."""
    from depvoyage.extractors import http_target

    target = http_target(path, scope, verb, value, line, ports)
    if not target or target.startswith("config:"):
        return target or ""
    url = urlsplit(target[4:])
    return endpoint(verb, url.netloc.lower(), url.path or "/") or ""


def setter_default(expr, defaults, resolver):
    """Expose a literal WebClient field initializer only when a lone setter can override it."""
    if expr.type != "binary_expression" or text(field(expr, "operator")) != "+":
        return None
    name = text(field(expr, "left")).removeprefix("this.")
    suffix = string(field(expr, "right"))
    default = defaults.get(name)
    writes = resolver.writes.get((None, name), [])
    if not default or suffix is None or len(writes) != 2 or default not in writes:
        return None
    other = next(v for v in writes if v != default)
    if not other or other.type != "identifier" or other.parent.type != "assignment_expression":
        return None
    if text(field(other.parent, "left")) != "this." + name:
        return None
    method = other.parent
    while method and method.type != "method_declaration":
        if method.type in ("constructor_declaration", "class_declaration"):
            return None
        method = method.parent
    if not method or text(field(method, "name")) != "set" + name[:1].upper() + name[1:]:
        return None
    params = field(method, "parameters").named_children
    if len(params) == 1 and text(field(params[0], "name")) == text(other):
        return string(default) + suffix, default.start_point.row + 1


def webclient(node, resolver):
    evaluate = resolver.evaluate
    if text(field(node, "name")) != "uri":
        return
    call = field(node, "object")
    if not call or call.type != "method_invocation":
        return
    verb = text(field(call, "name")).upper()
    if verb not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        return
    client = field(call, "object")
    builder = text(field(client, "name")) == "build" if client else False
    receiver = field(client, "object") if builder else client
    if not receiver:
        return
    method = None
    cls = node.parent
    while cls and cls.type != "class_declaration":
        if cls.type == "method_declaration":
            method = cls
        cls = cls.parent
    if not cls or not method:
        return
    # Avoid resolving a parameter or local variable as a field default.
    shadowed = set()
    pending = [method]
    while pending:
        child = pending.pop()
        if child.type in ("formal_parameter", "variable_declarator"):
            shadowed.add(text(field(child, "name")))
        elif child.type == "assignment_expression":
            shadowed.add(text(field(child, "left")).removeprefix("this."))
        pending.extend(child.named_children)
    fields = set()
    defaults = {}
    for decl in field(cls, "body").named_children:
        if decl.type != "field_declaration":
            continue
        typ = text(field(decl, "type"))
        for var in decl.named_children:
            if var.type != "variable_declarator":
                continue
            name = text(field(var, "name"))
            if name in shadowed:
                continue
            if typ == ("WebClient.Builder" if builder else "WebClient"):
                fields.add(name)
            elif typ == "String" and string(field(var, "value")):
                defaults[name] = field(var, "value")
    args = field(node, "arguments").named_children
    if not args:
        return
    value = evaluate(args[0])
    default_line = None
    if fallback := setter_default(args[0], defaults, resolver):
        value, default_line = fallback
    if receiver.type == "method_invocation":
        factory = text(field(receiver, "object")).removeprefix("this.")
        if builder:
            if text(field(receiver, "name")) != "baseUrl" or factory not in fields | {"WebClient.builder()"}:
                return
        elif factory != "WebClient" or text(field(receiver, "name")) != "create":
            return
        bases = field(receiver, "arguments").named_children
        if len(bases) == 1 and value and value.startswith("/") and not value.startswith("//"):
            base = evaluate(bases[0])
            value = base.rstrip("/") + value if base else None
    elif text(receiver).removeprefix("this.") not in fields:
        return
    yield verb, value, field(node, "name").start_point.row + 1, default_line


def resolve(db):
    db.execute("DELETE FROM edges WHERE rel='spring_handler'")
    db.execute("DELETE FROM bindings WHERE role IN ('spring_proof','spring_lookup')")
    apps = {}
    for path, dst in db.execute("SELECT path,dst FROM edges WHERE rel='application_name'"):
        module = path.rsplit("src/main/resources/", 1)[0]
        apps.setdefault(module, set()).add(dst.removeprefix("service:"))
    if not apps:
        return
    # Two modules with one application name need an operator declaration.
    declared = {}
    for (symbol,) in db.execute("SELECT symbol FROM bindings WHERE role='svc_declared'"):
        row = json.loads(symbol)
        for name in (row["name"].lower(), *row.get("hosts", ())):
            declared.setdefault(name, set()).add(row["path"])
    claimed = {}
    for module, names in apps.items():
        for name in names:
            claimed.setdefault(name, set()).add(module)

    def owns(host, module):
        if host in declared:
            return len(declared[host]) == 1 and module.startswith(next(iter(declared[host])))
        return len(claimed[host]) == 1

    mounted = mounts(db)
    edges = []
    proofs = set()
    for path, src, dst, line in db.execute(
        "SELECT path,src,dst,line FROM edges WHERE rel='handles' AND (dst LIKE 'route:%' OR dst LIKE 'scoped-route:%')"
    ):
        module, sep, _ = path.rpartition("src/main/java/")
        hosts = apps.get(module, set())
        if not sep or len(hosts) != 1 or not owns(next(iter(hosts)), module):
            continue
        verb, _, route = dst.partition(":")[2].partition(" ")
        if dst.startswith("scoped-route:"):
            route = route.partition(" ")[2]
        if module in mounted:
            if not mounted[module]:
                continue
            route = mounted[module].prefix + route
        key = endpoint(verb, next(iter(hosts)), route)
        if key:
            edges.append((path, key, "spring_handler", src, line))
            if module in mounted and (path, key) not in proofs:
                from depvoyage.context import endpoint_key

                proofs.add((path, key))
                record_mount(db, path, key, mounted[module])
                db.execute(
                    "INSERT INTO bindings VALUES(?,?,?,?,?)",
                    (path, endpoint_key(key, "spring_handler"), "spring_lookup", key, line),
                )
    db.executemany("INSERT INTO edges VALUES(?,?,?,?,?)", edges)


def feign(node, verb, value, path, scope, line, ports):
    """None means a server mapping. Empty means an unresolved client."""
    parent = node.parent.parent
    if not parent or parent.type != "interface_declaration":
        return None
    for child in parent.named_children:
        if child.type != "modifiers":
            continue
        for ann in child.named_children:
            if text(field(ann, "name")).split(".")[-1] != "FeignClient":
                continue
            args = field(ann, "arguments")
            opts = {}
            for arg in args.named_children if args else []:
                if arg.type == "element_value_pair":
                    opts[text(field(arg, "key"))] = string(field(arg, "value"))
                else:
                    opts["value"] = string(arg)
            host = opts.get("name", opts.get("value"))
            prefix = opts.get("path", "")
            if prefix is None or value is None or "$" in prefix + value:
                return ""
            route = prefix.rstrip("/") + "/" + value.lstrip("/") if value else prefix
            route = "/" + route.lstrip("/")
            if "url" in opts:
                address = opts["url"]
                return (
                    client_target(path, scope, verb, address.rstrip("/") + route, line, ports)
                    if address
                    else ""
                )
            if not host or not HOST.fullmatch(host):
                return ""
            return endpoint(verb, host, route) or ""
    return None


def apply_profile(db):
    """Materialize per-directory overrides and restore defaults when overrides disappear."""
    from depvoyage.engine import store_edge

    settings = {}
    paths = set()
    for row in db.execute("""SELECT path,src,rel,dst,line FROM spring_settings ORDER BY path,line"""):
        path, src, rel, dst, line = row
        file = Path(path)
        paths.add(path)
        key = (
            (file.parent, "application")
            if rel in ("application_name", "unresolved_application")
            else (file.parent, rel, src)
        )
        priority = (file.name.startswith("application-"), file.suffix == ".properties", path, line)
        if key not in settings or priority > settings[key][0]:
            settings[key] = priority, row
    expected = {path: set() for path in paths}
    for _, row in settings.values():
        expected[row[0]].add(row[1:])
    for path, rows in expected.items():
        if rows == set(db.execute("SELECT src,rel,dst,line FROM edges WHERE path=?", (path,))):
            continue
        for table in ("edges", "words", "concepts", "excerpts"):
            db.execute(f"DELETE FROM {table} WHERE path=?", (path,))
        for src, rel, dst, line in sorted(rows):
            db.execute(
                "INSERT OR IGNORE INTO excerpts VALUES(?,?,?)", (path, line, "[configuration value omitted]")
            )
            store_edge(db, path, src, rel, dst, line)
