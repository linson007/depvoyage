"""Conservative Go kit HTTP route to endpoint factory and service candidates."""

import re
from collections import defaultdict
from pathlib import PurePosixPath

from depvoyage.grpc_links import nodes, receiver
from depvoyage.languages import field, text

ROUTE = re.compile(r'\w+\.Methods\("(GET|POST|PUT|DELETE|PATCH)"\)\.Path\("(/[\w./-]*)"\)\.Handler')


def extract(path, tree, ports):
    if path.endswith("_test.go") or "/vendor/" in "/" + path:
        return
    package = next((text(n) for n in nodes(tree, "package_identifier")), None)
    if not package:
        return

    def add(key, role, value, node):
        ports.append((package + ":" + key, "kit_" + role, value, node.start_point.row + 1))

    for fn in tree.named_children:
        if fn.type not in ("function_declaration", "method_declaration"):
            continue
        name = text(field(fn, "name"))
        if fn.type == "method_declaration":
            _, owner = receiver(fn)
            if owner and name[:1].isupper():
                add(owner + "." + name, "method", f"go:{path}.{owner}.{name}", fn)
            continue
        body = field(fn, "body")
        if not body:
            continue
        if name.startswith("New"):
            result = text(field(fn, "result"))
            for ret in nodes(body, "return_statement", skip=("func_literal",)):
                m = re.match(r"return\s+&(\w+)\s*\{", text(ret))
                if m and result:
                    add(result, "constructor", m[1], ret)
        if name.startswith("Make") and name.endswith("Endpoint"):
            params = field(fn, "parameters").named_children
            if params:
                var = text(field(params[0], "name"))
                interface = text(field(params[0], "type"))
                for call in nodes(body, "call_expression"):
                    selector = field(call, "function")
                    if selector.type == "selector_expression" and text(field(selector, "operand")) == var:
                        add(name, "invokes", interface + "." + text(field(selector, "field")), call)
        for item in nodes(body, "keyed_element"):
            key = text(field(item, "key"))
            if not key.endswith("Endpoint"):
                continue
            for call in nodes(field(item, "value"), "call_expression"):
                factory = text(field(call, "function"))
                if re.fullmatch(r"Make\w+Endpoint", factory):
                    add(key, "factory", factory, item)
        for call in nodes(body, "call_expression"):
            route = ROUTE.fullmatch(text(field(call, "function")))
            if not route:
                continue
            for new in nodes(field(call, "arguments"), "call_expression"):
                if not text(field(new, "function")).endswith(".NewServer"):
                    continue
                args = field(new, "arguments").named_children
                if len(args) < 2:
                    continue
                endpoints = [
                    text(field(n, "field"))
                    for n in nodes(args[1], "selector_expression")
                    if text(field(n, "field")).endswith("Endpoint")
                ]
                if len(endpoints) == 1:
                    add(endpoints[0], "route", route[1] + " " + route[2], call)


def resolve(db):
    db.execute("DELETE FROM edges WHERE rel='go_http_handler'")
    facts = defaultdict(set)
    routes = []
    for path, symbol, role, node, line in db.execute(
        "SELECT path,symbol,role,node,line FROM bindings WHERE role GLOB 'kit_*' OR role='deploy_host'"
    ):
        folder = PurePosixPath(path).parent
        if role == "deploy_host":
            facts[folder, "host", symbol].add(node)
            continue
        package, key = symbol.split(":", 1)
        scope = (folder, package)
        if role == "kit_route":
            routes.append((scope, key, node))
        else:
            facts[scope, role, key].add((path, node, line))
    for scope, key, route in routes:
        folder, package = scope
        if package not in facts[folder, "host", package]:
            continue

        def unique(role, k):
            values = facts[scope, "kit_" + role, k]
            return next(iter(values)) if len(values) == 1 else (None, None, None)

        _, factory, _ = unique("factory", key)
        _, invocation, _ = unique("invokes", factory)
        if not invocation:
            continue
        interface, method = invocation.rsplit(".", 1)
        _, owner, _ = unique("constructor", interface)
        path, target, line = unique("method", f"{owner}.{method}")
        if target:
            verb, uri = route.split(" ")
            db.execute(
                "INSERT INTO edges VALUES(?,?,?,?,?)",
                (path, f"service-http:{verb} {package}{uri}", "go_http_handler", target, line),
            )
