"""Join Spring WebClient defaults to service names and controller mappings."""

import json
import re
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage.languages import field, string, text

HOST = re.compile(r"[a-z][a-z0-9-]*")


def application(path, source, profile=None):
    """Read scalar paths in default and simple on-profile YAML documents only."""
    import yaml

    from depvoyage.extractors import config, configured, destination, setting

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
    for key, (value, line) in values.items():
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


def endpoint(verb, host, route):
    path = re.sub(r"\{[A-Za-z_]\w*\}", "{}", route)
    if not re.fullmatch(r"/[\w./{}-]*", path) or "{" in path.replace("{}", ""):
        return None
    return f"service-http:{verb} {host}{path}"


def webclient(node):
    if text(field(node, "name")) != "uri":
        return
    call = field(node, "object")
    if not call or call.type != "method_invocation":
        return
    chain = re.fullmatch(r"(\w+)\.build\(\)\.(get|post|put|patch|delete)\(\)", re.sub(r"\s+", "", text(call)))
    if not chain:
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
    builders = set()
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
            if typ == "WebClient.Builder":
                builders.add(name)
            elif typ == "String":
                defaults[name] = string(field(var, "value"))
    args = field(node, "arguments").named_children
    if chain[1] not in builders or not args:
        return
    value = string(args[0])
    if args[0].type == "binary_expression" and text(field(args[0], "operator")) == "+":
        base = defaults.get(text(field(args[0], "left")))
        suffix = string(field(args[0], "right"))
        if base and suffix:
            value = base + suffix
    if not value:
        return
    try:
        url = urlsplit(value)
    except ValueError:
        return
    if url.scheme in ("http", "https") and HOST.fullmatch(url.netloc):
        target = endpoint(chain[2].upper(), url.netloc, url.path)
        if target:
            yield target, field(node, "name").start_point.row + 1


def resolve(db):
    db.execute("DELETE FROM edges WHERE rel='spring_handler'")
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

    edges = []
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
        key = endpoint(verb, next(iter(hosts)), route)
        if key:
            edges.append((path, key, "spring_handler", src, line))
    db.executemany("INSERT INTO edges VALUES(?,?,?,?,?)", edges)


def feign(node, verb, value):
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
            if "url" in opts or not host or not HOST.fullmatch(host) or prefix is None or value is None:
                return ""
            return endpoint(verb, host, "/" + (prefix.strip("/") + "/" + value.lstrip("/")).lstrip("/")) or ""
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
