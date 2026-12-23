"""Join Spring WebClient defaults to service names and controller mappings."""

import re
from urllib.parse import urlsplit

from depvoyage.languages import field, string, text

HOST = re.compile(r"[a-z][a-z0-9-]*")


def application(path, source):
    if "/src/main/resources/" not in "/" + path or "spring" not in source:
        return
    import yaml

    try:
        # Read scalar nodes only. Never construct application-specific YAML objects.
        docs = list(yaml.compose_all(source, Loader=yaml.BaseLoader))
    except yaml.YAMLError as exc:
        raise ValueError("Invalid application YAML") from exc
    names = []
    for i, node in enumerate(docs):
        for key in ("spring", "application", "name"):
            if not isinstance(node, yaml.MappingNode):
                break
            values = [v for k, v in node.value if isinstance(k, yaml.ScalarNode) and k.value == key]
            if len(values) != 1:
                break
            node = values[0]
        else:
            if i or not isinstance(node, yaml.ScalarNode) or not HOST.fullmatch(node.value):
                return
            names.append((node.value, node.start_mark.line + 1))
    if names:
        name, line = names[0]
        yield "spring:" + path, "application_name", "service:" + name, line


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
    edges = []
    for path, src, dst, line in db.execute(
        "SELECT path,src,dst,line FROM edges WHERE rel='handles' AND dst LIKE 'route:%'"
    ):
        module, sep, _ = path.rpartition("src/main/java/")
        hosts = apps.get(module, set())
        if not sep or len(hosts) != 1:
            continue
        verb, _, route = dst.removeprefix("route:").partition(" ")
        key = endpoint(verb, next(iter(hosts)), route)
        if key:
            edges.append((path, key, "spring_handler", src, line))
    db.executemany("INSERT INTO edges VALUES(?,?,?,?,?)", edges)
