"""Offline extractors emit (source, relation, target, line) facts."""

import ast
import json
import re
import symtable
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage import deployment, flow
from depvoyage import schemas, services, values
from depvoyage.contracts import openapi
from depvoyage.java_context import maven
from depvoyage.packages import MANIFESTS, dependencies
from depvoyage.json_util import unique
from depvoyage.py_links import bindings, local_versions, resolved_loops
from depvoyage.regions import python_regions
from depvoyage.relations import OBSERVATIONS

VERBS = {"post", "put", "delete", "get", "patch"}


def endpoint(value):
    try:
        url = urlsplit(value)
        if url.scheme in ("http", "https") and url.hostname and url.username is None and url.password is None:
            return "url:" + url._replace(query="", fragment="").geturl()
    except ValueError:
        pass


def literal(call, key):
    arg = next((k.value for k in call.keywords if k.arg == key), None)
    if arg is None and call.args:
        arg = call.args[0]
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return arg.value


class Extract(ast.NodeVisitor):
    def __init__(self, path):
        self.scope = "python:" + path
        self.edges = []

    def visit_FunctionDef(self, node):
        previous = self.scope
        self.scope += "." + node.name
        self.generic_visit(node)
        self.scope = previous

    visit_AsyncFunctionDef = visit_ClassDef = visit_FunctionDef

    def topic(self, node, relation, value):
        if value is None:
            arg = next(
                (k.value for k in node.keywords if k.arg == "topic"), node.args[0] if node.args else None
            )
            # A lone publish argument is the message.
            if relation == "publishes" and node.func.attr == "publish" and len(node.args) < 2:
                arg = next((k.value for k in node.keywords if k.arg == "topic"), None)
            value = self.values.evaluate(arg)
        return topic_target(self.path, self.scope, relation, value, node.lineno, self.ports)

    def url(self, node, owner, verb, arg):
        value = self.values.evaluate(arg)
        base = self.bases.get(owner)
        if base is not None and value and value.startswith("/"):
            value = (self.values.evaluate(base) or values.UNKNOWN).rstrip("/") + value
        return http_target(self.path, self.scope, verb.upper(), value, node.lineno, self.ports)

    def integration(self, node):
        constructor = ast.unparse(node.func).split(".")[-1]
        if constructor in ("KafkaConsumer", "AIOKafkaConsumer") and node.args:
            return "consumes", self.topic(
                node, "consumes", literal(node, "topic")
            ) or f"unresolved:{self.scope}:{node.lineno}"
        if not isinstance(node.func, ast.Attribute):
            return
        method = node.func.attr
        owner = ast.unparse(node.func.value)
        target = relation = None
        if method in {"publish", "subscriber", "subscribe"}:
            value = literal(node, "topic")
            # publish(message, topic=...) or publish(topic, message)
            if (
                method == "publish"
                and len(node.args) < 2
                and not any(k.arg == "topic" for k in node.keywords)
            ):
                value = None
            relation = "publishes" if method == "publish" else "consumes"
            target = self.topic(node, relation, value)
        elif method in ("send", "send_and_wait") and owner in self.producers:
            relation = "publishes"
            target = self.topic(node, relation, literal(node, "topic"))
        elif method == "request" and owner in self.clients:
            verb = (literal(node, "method") or "").lower()
            arg = next(
                (k.value for k in node.keywords if k.arg == "url"),
                node.args[1] if len(node.args) > 1 else None,
            )
            relation = "calls_" + (verb if verb in VERBS else "http")
            target = self.url(node, owner, verb, arg)
        elif method in VERBS and owner in self.clients:
            relation = "calls_" + method
            arg = next(
                (k.value for k in node.keywords if k.arg == "url"), node.args[0] if node.args else None
            )
            target = self.url(node, owner, method, arg)
        elif method in VERBS | {"route", "api_route"} and owner in self.routers:
            route = literal(node, "path")
            prefix = self.routers[owner]
            verbs = [method]
            if method in ("route", "api_route"):
                methods = next((k.value for k in node.keywords if k.arg == "methods"), None)
                verbs = (
                    ["get"]
                    if methods is None
                    else [
                        v.value.lower()
                        for v in getattr(methods, "elts", [])
                        if isinstance(v, ast.Constant)
                        and isinstance(v.value, str)
                        and v.value.lower() in VERBS
                    ]
                )
            if route and route.startswith("/") and prefix is not None and verbs:
                for verb in verbs[1:]:
                    self.edges.append(
                        (self.scope, "handles", "route:" + verb.upper() + " " + prefix + route, node.lineno)
                    )
                target = "route:" + verbs[0].upper() + " " + prefix + route
            relation = "handles"
        if relation in ("publishes", "consumes") or (relation and relation.startswith("calls_")):
            arg = next(
                (k.value for k in node.keywords if k.arg in ("topic", "url")),
                node.args[0] if node.args else None,
            )
            if isinstance(arg, ast.Call) and ast.unparse(arg.func) == "os.getenv":
                key = literal(arg, "key")
                if key:
                    target = config(self.path, key)
        if relation:
            return relation, target or f"unresolved:{self.scope}:{node.lineno}"


def config(path, name):
    parent = str(Path(path).parent)
    if "/src/main/java/" in "/" + path:
        parent = ("/" + path).split("/src/main/java/")[0].lstrip("/") or "."
    elif parent.endswith("src/main/resources"):
        parent = parent[: -len("src/main/resources")].rstrip("/") or "."
    return f"config:{parent}/{name}"


def setting(name):
    """Classify a configuration key by its last word."""
    word = re.sub(r"([a-z0-9])([A-Z])", r"\1.\2", name)
    parts = re.split(r"[._-]", word)
    if len(parts) < 2:
        return None
    return {"topic": "topic", "url": "url", "uri": "url", "endpoint": "url"}.get(parts[-1].lower())


def configured(value):
    """Use a visible non-local default. Runtime overrides remain unknown."""
    text, default = values.settle(value)
    if default and values.REFERENCE.fullmatch(text) and values.remote(default):
        return default
    return text


def destination(path, kind, value):
    if not value:
        return None
    placeholder = re.fullmatch(r"\$\{([\w.-]+)\}", value)
    if placeholder:
        return config(path, placeholder[1])
    if kind == "topic":
        return "topic:" + value if re.fullmatch(r"[\w.-]+", value) else None
    return endpoint(value)


class PythonGraph(Extract):
    """Syntactic dependencies. Use reaching definitions for supported local reassignments."""

    def __init__(self, path, tree, versions, unreachable, loops, nested_locals, ports=None):
        self.values = PythonValues(tree)
        self.ports = ports
        self.bases = {}
        self.nested_locals = nested_locals
        self.loops = loops
        self.unreachable = unreachable
        self.versions = versions
        super().__init__(path)
        self.path = path
        self.clients = {
            "client",
            "self.client",
            "requests",
            "httpx",
            "requests.Session()",
            "httpx.Client()",
            "httpx.AsyncClient()",
        }
        self.producers = set()
        self.routers = {"app": "", "router": ""}
        for stmt in ast.walk(tree):
            if (
                isinstance(stmt, ast.withitem)
                and stmt.optional_vars
                and isinstance(stmt.context_expr, ast.Call)
            ):
                name, call = ast.unparse(stmt.optional_vars), stmt.context_expr
            elif isinstance(stmt, (ast.Assign, ast.AnnAssign)) and isinstance(stmt.value, ast.Call):
                name = ast.unparse(stmt.targets[0] if isinstance(stmt, ast.Assign) else stmt.target)
                call = stmt.value
            else:
                continue
            ctor = ast.unparse(call.func)
            if ctor in ("requests.Session", "requests.session", "httpx.Client", "httpx.AsyncClient"):
                self.clients.add(name)
                self.bases[name] = next((kw.value for kw in call.keywords if kw.arg == "base_url"), None)
            if ctor.split(".")[-1] in ("KafkaProducer", "AIOKafkaProducer"):
                self.producers.add(name)
            if ctor.split(".")[-1] in ("APIRouter", "Blueprint", "FastAPI", "Flask"):
                prefix = next((kw.value for kw in call.keywords if kw.arg in ("prefix", "url_prefix")), None)
                self.routers[name] = (
                    ""
                    if prefix is None
                    else prefix.value.rstrip("/")
                    if isinstance(prefix, ast.Constant) and isinstance(prefix.value, str)
                    else None
                )
        self.module = self.scope
        self.functions = {n.name for n in tree.body if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))}
        self.assigned = set()
        self.guards = []
        self.in_function = False

    def visit(self, node):
        if node not in self.unreachable:
            return super().visit(node)

    def visit_FunctionDef(self, node):
        previous = self.in_function, self.guards, self.assigned
        self.assigned = {
            n.id
            for n in ast.walk(node)
            if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Store) and n not in self.nested_locals
        }
        self.in_function, self.guards = True, []
        super().visit_FunctionDef(node)
        self.in_function, self.guards, self.assigned = previous

    visit_AsyncFunctionDef = visit_FunctionDef

    def variable(self, name):
        return f"value:{self.scope}:{name}"

    def flow(self, expr, target, line, *, call_input=False):
        if not self.in_function:
            return
        if not call_input:  # visit_Call emits guards once, including zero-argument calls.
            for guard in self.guards:
                self.edges.append((guard, "controls", target, line))
        if expr is None:
            return
        names = set()
        for node in ast.walk(expr):
            if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
                if node.value not in self.nested_locals:
                    names.add(ast.unparse(node))
            elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
                if node not in self.nested_locals:
                    names.update(self.versions.get(node, (node.id,)))
            elif (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func not in self.nested_locals
                and node.func.id in self.functions
            ):
                relation = "call_returns_to" if call_input else "returns_to"
                self.edges.append((self.module + "." + node.func.id, relation, target, line))
        relation = "call_flows_to" if call_input else "flows_to"
        for name in sorted(names - self.functions):
            self.edges.append((self.variable(name), relation, target, line))

    def visit_Assign(self, node):
        for target in node.targets:
            if isinstance(target, (ast.Name, ast.Attribute)):
                name = self.versions.get(target, (ast.unparse(target),))[0]
                self.flow(node.value, self.variable(name), node.lineno)
        self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if node.value:
            name = self.versions.get(node.target, (ast.unparse(node.target),))[0]
            self.flow(node.value, self.variable(name), node.lineno)
        self.generic_visit(node)

    def visit_Return(self, node):
        self.flow(node.value, self.scope, node.lineno)
        self.generic_visit(node)

    def visit_Raise(self, node):
        self.flow(node, f"raise:{self.scope}:{node.lineno}", node.lineno)
        self.generic_visit(node)

    def visit_If(self, node):
        self.visit_branches(node, node.test)

    visit_While = visit_If

    def visit_For(self, node):
        targets = self.loops[node]
        if targets is None:
            return self.generic_visit(node)
        self.visit_branches(node, node.iter, targets.items())

    visit_AsyncFor = visit_For

    def visit_branches(self, node, expr, targets=()):
        self.visit(expr)
        for outcome, body in (("true", node.body), ("false", node.orelse)):
            if not body:
                continue
            guard = f"condition:{self.scope}:{node.lineno}:{outcome}"
            self.flow(expr, guard, node.lineno)
            self.guards.append(guard)
            if outcome == "true":
                for target, inputs in targets:
                    name = self.versions.get(target, (target.id,))[0]
                    # Group the original reads so even an empty capture gets one guard.
                    self.flow(ast.Tuple(elts=inputs, ctx=ast.Load()), self.variable(name), node.lineno)
            for stmt in body:
                self.visit(stmt)
            self.guards.pop()

    def visit_Call(self, node):
        self.generic_visit(node)
        if (
            isinstance(node.func, ast.Name)
            and node.func not in self.nested_locals
            and node.func.id in self.functions
        ):
            result = "calls", self.module + "." + node.func.id
        else:
            result = self.integration(node)
        if not result:
            return
        rel, target = result
        self.edges.append((self.scope, rel, target, node.lineno))
        if rel.startswith("calls_") and target.startswith("url:"):
            for kw in node.keywords:
                if kw.arg != "timeout":
                    continue
                value = kw.value
                if (
                    isinstance(value, ast.Call)
                    and ast.unparse(value.func) in ("int", "float")
                    and len(value.args) == 1
                ):
                    value = value.args[0]
                if isinstance(value, ast.Call) and ast.unparse(value.func) == "os.getenv":
                    key = literal(value, "key")
                    if key and re.fullmatch(r"[\w.-]+", key):
                        self.edges.append((config(self.path, key), "timeout_for", target, node.lineno))
        if rel in ("consumes", "handles"):
            return
        for arg in [*node.args, *(k.value for k in node.keywords)]:
            if (
                rel == "calls"
                or isinstance(arg, ast.Attribute)
                or (isinstance(arg, ast.Name) and arg.id in self.assigned)
            ):
                self.flow(arg, target, node.lineno, call_input=rel == "calls")
        control = "call_controls" if rel == "calls" else "controls"
        for guard in self.guards:
            self.edges.append((guard, control, target, node.lineno))


class PythonValues(ast.NodeVisitor):
    """Evaluate literal, f-string and environment expressions with one visible write."""

    def __init__(self, tree):
        self.writes = {}
        self.scopes = {}
        self.scope = None
        self.visit(tree)

    def write(self, name, value):
        self.writes.setdefault((self.scope, name), []).append(value)

    def visit(self, node):
        self.scopes[node] = self.scope
        super().visit(node)

    def visit_FunctionDef(self, node):
        previous, self.scope = self.scope, (node, self.scope)
        for arg in ast.walk(node.args):
            if isinstance(arg, ast.arg):
                self.write(arg.arg, None)
        self.generic_visit(node)
        self.scope = previous

    visit_AsyncFunctionDef = visit_Lambda = visit_FunctionDef

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Store):
            self.write(node.id, None)

    def visit_Assign(self, node):
        if len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            self.write(node.targets[0].id, node.value)
            self.visit(node.value)
        else:
            self.generic_visit(node)

    def visit_AnnAssign(self, node):
        if isinstance(node.target, ast.Name) and node.value:
            self.write(node.target.id, node.value)
            self.visit(node.value)
        else:
            self.generic_visit(node)

    def evaluate(self, node, scope=None, depth=0):
        if node is None or depth > 8:
            return None
        if isinstance(node, ast.Constant):
            return node.value if isinstance(node.value, str) else None
        scope = self.scopes.get(node, scope)

        def inner(child):
            return self.evaluate(child, scope, depth + 1)

        if isinstance(node, ast.JoinedStr):
            return "".join(
                inner(part.value if isinstance(part, ast.FormattedValue) else part) or values.UNKNOWN
                for part in node.values
            )
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
            left, right = inner(node.left), inner(node.right)
            return (left or values.UNKNOWN) + (right or values.UNKNOWN) if left or right else None
        if isinstance(node, ast.Name):
            while True:
                if (scope, node.id) in self.writes:
                    found = self.writes[scope, node.id]
                    return self.evaluate(found[0], scope, depth + 1) if len(found) == 1 else None
                if scope is None:
                    return values.Values.external(node.id)
                scope = scope[1]
        if isinstance(node, ast.Attribute):
            name = ast.unparse(node)
            return values.Values.external(name) if re.fullmatch(r"[\w.]+", name) else None
        key = default = None
        if isinstance(node, ast.Subscript) and ast.unparse(node.value) == "os.environ":
            key = node.slice
        elif isinstance(node, ast.Call):
            name = ast.unparse(node.func)
            if name in ("os.getenv", "os.environ.get") and node.args:
                key, default = node.args[0], node.args[1] if len(node.args) > 1 else None
            elif isinstance(node.func, ast.Attribute) and node.func.attr == "rstrip":
                return inner(node.func.value)
        if (
            isinstance(key, ast.Constant)
            and isinstance(key.value, str)
            and re.fullmatch(r"[\w.-]+", key.value)
        ):
            fallback = inner(default)
            return "${" + key.value + (":" + fallback if fallback and "{" not in fallback else "") + "}"
        return None

    def exported(self, path):
        stem = Path(path).stem
        for (scope, name), found in self.writes.items():
            if (
                scope is None
                and len(found) == 1
                and found[0] is not None
                and values.NAMED.search(stem + " " + name)
            ):
                value = self.evaluate(found[0])
                if value and values.UNKNOWN not in value:
                    yield stem + "." + name, value, found[0].lineno


def constants(path, rows, ports):
    """Retain only topic names and URLs. Drop other literal values."""
    for name, value, line in rows:
        value = configured(value)
        if target := endpoint(value):
            ports.append((name, "svc_const", target, line))
        elif re.search(r"topic|queue|channel|event", name, re.I) and re.fullmatch(r"[\w.-]{1,249}", value):
            ports.append((name, "svc_const", "topic:" + value, line))


def http_target(path, scope, verb, value, line, ports):
    """Return a visible target and record configured bases for a later join."""
    if value is None:
        return None
    value, default = values.settle(value)
    match = re.match(r"\$\{(" + values.KEY + r")\}", value)
    if not match:
        host = value.split("/")[2] if value.count("/") > 1 else value
        return None if values.UNKNOWN in host else endpoint(re.sub(r"[?#].*", "", value))
    if ports is not None:
        suffix = re.sub(r"[?#].*", "", value[match.end() :])
        if default is not None:
            safe = endpoint(default) if values.remote(default) else None
            default = safe[4:] if safe else None
        ports.append((json.dumps([verb, match[1], suffix, default]), "svc_url", scope, line))
    return None if match.end() < len(value) or match[1].startswith("@") else config(path, match[1])


def topic_target(path, scope, relation, value, line, ports):
    if value is None:
        return None
    value, default = values.settle(value)
    match = re.fullmatch(r"\$\{(" + values.KEY + r")\}", value)
    if match and ports is not None and (default or match[1].startswith("@")):
        ports.append((json.dumps([relation, match[1], default]), "svc_topic", scope, line))
        return None
    return destination(path, "topic", value) if values.UNKNOWN not in value else None


def python(path, source, regions=None, ports=None, flows=None):
    tree = ast.parse(source)
    if flows is not None:
        flows.extend(flow.graphs(tree))
    unreachable = set()
    literals = {}
    try:
        module = symtable.symtable(source, path, "exec")
    except SyntaxError:
        # Some parseable trees have invalid scope declarations.
        module = None
    nested_locals = set()
    versions = local_versions(tree, unreachable, literals, module, nested_locals)
    loops = resolved_loops(tree, literals)
    if ports is not None:
        ports.extend(
            bindings(path, tree, versions, unreachable, loops, module=module, nested_locals=nested_locals)
        )
    if regions is not None:
        regions.extend(python_regions(tree))
    visitor = PythonGraph(path, tree, versions, unreachable, loops, nested_locals, ports)
    visitor.visit(tree)
    if ports is not None:
        constants(path, visitor.values.exported(path), ports)
    return list(dict.fromkeys(visitor.edges))


def markdown(path, source):
    return [
        ("doc:" + path, "mentions", url, n)
        for n, line in enumerate(source.split("\n"), 1)
        for match in re.findall(r"https?://[^\s)<>]+", line)
        if (url := endpoint(match.rstrip(".,;")))
    ]


def properties(path, source, profile=None):
    for n, line in enumerate(source.split("\n"), 1):
        context = re.fullmatch(r"\s*server\.servlet\.context-path\s*=\s*(/[\w./-]*)\s*", line)
        if context:
            yield config(path, "server.servlet.context-path"), "context_path", context[1], n
        app = re.fullmatch(r"\s*spring\.application\.name\s*=\s*([a-z][a-z0-9-]*)\s*", line)
        if app:
            yield "spring:" + path, "application_name", "service:" + app[1], n
        elif profile and re.match(r"\s*spring\.application\.name\s*=", line):
            yield "spring:" + path, "unresolved_application", f"unresolved:{path}:{n}", n
        timeout = re.fullmatch(
            r"\s*([\w.-]+[._]timeout(?:[._](?:ms|seconds))?)\s*=\s*(\d{1,9}(?:\.\d{1,6})?(?:ms|s)?)\s*",
            line,
            re.IGNORECASE,
        )
        if timeout:
            yield config(path, timeout[1]), "timeout_value", "duration:" + timeout[2], n
        match = re.fullmatch(r"\s*([\w.-]+)\s*=\s*(\S+)\s*", line)
        kind = setting(match[1]) if match else None
        if kind:
            target = destination(path, kind, configured(match[2]))
            if target or profile:
                yield config(path, match[1]), "resolves_to", target or f"unresolved:{path}:{n}", n


HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", "CONNECT")
KAFKA_TOPIC = re.compile(r"(?!\.{1,2}$)[A-Za-z0-9._-]{1,249}")
KAFKA_CLUSTER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


def valid_topic(target):
    cluster, sep, name = target.removeprefix("topic:").partition("/")
    return target.startswith("topic:") and (
        (KAFKA_CLUSTER.fullmatch(cluster) and KAFKA_TOPIC.fullmatch(name))
        if sep
        else KAFKA_TOPIC.fullmatch(cluster)
    )


def valid_table(target):
    """Accept only qualified database identities and canonical, simple table names."""
    database, sep, name = target.removeprefix("table:").partition("/")
    return (
        target.startswith("table:")
        and sep
        and services.NAME.fullmatch(database)
        and name == name.lower()
        and re.fullmatch(r"[\w$]+(?:\.[\w$]+)*", name)
    )


def manifest(path, source):
    """Explicit, one-record-per-line facts. Never accept arbitrary SQL or code."""
    for n, line in enumerate(source.split("\n"), 1):
        if not line.strip():
            continue
        try:
            row = json.loads(line, object_pairs_hook=unique)
        except json.JSONDecodeError as exc:
            raise json.JSONDecodeError(
                exc.msg, source, sum(len(part) + 1 for part in source.split("\n")[: n - 1]) + exc.pos
            ) from exc
        if not isinstance(row, dict):
            raise json.JSONDecodeError("Expected an object", line, 0)
        src, rel, dst = (row.get(k) for k in ("source", "relation", "target"))
        if rel not in (
            "implements",
            "alias",
            "observed_call",
            "declared_call",
            "observed_publish",
            "observed_consume",
            "declared_publish",
            "declared_consume",
            "observed_read",
            "observed_write",
            "declared_read",
            "declared_write",
            "requires",
            "constraint",
            "maps_to",
            "owned_by",
            "blocks",
            "supports",
        ):
            raise ValueError("Unknown manifest relation")
        if (
            rel in ("declared_call", "observed_call")
            and "method" in row
            and (row["method"] not in HTTP_METHODS or len(line) > 400)
        ):
            raise ValueError("Expected an HTTP method and a bounded manifest line")
        if rel in OBSERVATIONS:
            if len(line) > 400:
                raise ValueError("Observation exceeds excerpt limit")
            stamp = row.get("observed_at")
            if (
                not isinstance(stamp, str)
                or not isinstance(row.get("environment"), str)
                or not row["environment"]
            ):
                raise ValueError("Observation needs timestamp and environment")
            if not datetime.fromisoformat(stamp.replace("Z", "+00:00")).tzinfo:
                raise ValueError("Observation needs a timezone")
        for node in (src, dst):
            if not isinstance(node, str) or not re.fullmatch(r"[a-z]+:.{1,480}", node):
                raise ValueError("Expected a typed identifier")
            if node.startswith("url:") and endpoint(node[4:]) != node:
                raise ValueError("Use canonical URLs")
        if rel.endswith(("_publish", "_consume")) and (
            not re.fullmatch(r"service:[\w./-]+", src) or not valid_topic(dst) or "method" in row
        ):
            raise ValueError("Messaging evidence requires a service and a topic without an HTTP method")
        if rel.endswith(("_read", "_write")) and (
            not re.fullmatch(r"service:[\w./-]+", src) or not valid_table(dst) or "method" in row
        ):
            raise ValueError(
                "Database evidence requires a service and table:database/name without an HTTP method"
            )
        if rel.endswith(("_read", "_write", "_publish", "_consume")):
            allowed = {"source", "relation", "target"}
            if rel in OBSERVATIONS:
                allowed.update(("observed_at", "environment"))
            if row.keys() - allowed:
                raise ValueError("Keep only the interface identity and observation metadata")
        if rel in ("blocks", "supports"):
            conditions = row.get("conditions", [])
            if (
                not src.startswith("url:")
                or not dst.startswith("capability:")
                or len(line) > 400
                or not isinstance(conditions, list)
                or len(conditions) > 16
                or not all(isinstance(c, str) and 0 < len(c) <= 100 for c in conditions)
                or set(row) - {"source", "relation", "target", "conditions", "expires", "reference"}
            ):
                raise ValueError("Invalid endpoint policy")
            if "expires" in row:
                if not isinstance(row["expires"], str) or not re.fullmatch(
                    r"\d{4}-\d{2}-\d{2}", row["expires"]
                ):
                    raise ValueError("Invalid policy expiry")
                date.fromisoformat(row["expires"])
        if rel == "owned_by" and not dst.startswith("team:"):
            raise ValueError("Expected a team identifier")
        yield src, rel, dst, n


def compiled(path, source, regions=None, flows=None, ports=None, route_hints=None):
    from depvoyage.languages import parse

    return parse(path, source, regions, flows, ports, route_hints)


def kotlin(path, source):
    from depvoyage.languages import kotlin as parse

    return parse(path, source)


JAVASCRIPT = (
    "fetch",
    "axios",
    "producer.send",
    "consumer.subscribe",
    "express",
    "Router",
    "fastify",
    "TOPIC",
    "Topic",
    "gql",
)


def javascript(path, source, ports=None):
    from depvoyage.grpc_links import javascript as registrations

    yield from registrations(path, source)
    if any(name in source for name in JAVASCRIPT):
        yield from compiled(path, source, ports=ports)


def proto(path, source):
    from depvoyage.grpc_links import proto as declarations

    return declarations(path, source)


def spring_application(path, source, profile=None):
    from depvoyage.spring_links import application

    return application(path, source, profile)


def go_module(path, source):
    return dependencies(path, source)


def avro_lines(source):
    """Locate only direct fields of the outer record in validated JSON."""
    stack = []
    key = None
    lines = {}
    line = 1
    for match in re.finditer(r'"(?:\\.|[^"\\])*"|[{}\[\]\n:,]', source):
        token = match[0]
        if token == "\n":
            line += 1
        elif token in "[{":
            stack.append("fields" if stack == ["{"] and key == "fields" and token == "[" else token)
            key = None
        elif token in "]}":
            stack.pop()
            key = None
        elif token == ",":
            key = None
        elif token.startswith('"'):
            if key is None:
                key = json.loads(token)
            elif key == "name" and stack == ["{", "fields", "{"]:
                lines[json.loads(token)] = line
    return lines


def avro_type(spec, depth=0):
    """Summarize the type only. Never serialize nested defaults, docs or field values."""
    if depth >= 12:
        return None
    if isinstance(spec, str):
        return spec if re.fullmatch(r"[.\w]{1,256}", spec) else None
    if isinstance(spec, list) and 0 < len(spec) <= 32:
        parts = [avro_type(branch, depth + 1) for branch in spec]
        if all(parts):
            label = "|".join(parts)
            return label if len(label) <= 400 else None
    if isinstance(spec, dict):
        kind = spec.get("type")
        if kind in ("map", "array"):
            inner = avro_type(spec.get("values" if kind == "map" else "items"), depth + 1)
            return f"{kind}<{inner}>" if inner else None
        return avro_type(kind, depth + 1)
    return None


def avro_schema(path, source):
    """Index the schema identity and digest for offline compatibility checks."""
    document = json.loads(source)
    if isinstance(document, dict) and document.get("type") == "record":
        name = document.get("name")
        namespace = document.get("namespace", "")
        if isinstance(name, str) and isinstance(namespace, str):
            full = name if "." in name or not namespace else namespace + "." + name
            if re.fullmatch(r"[a-zA-Z_]\w*(?:\.[a-zA-Z_]\w*)*", full):
                yield "file:" + path, "declares_avro", "avro:" + full, 1
                fields = document.get("fields", [])
                if not isinstance(fields, list):
                    raise ValueError("Expected an Avro field list")
                locations = avro_lines(source)
                for item in fields:
                    if isinstance(item, dict) and isinstance(item.get("name"), str) and "type" in item:
                        label = item["name"]
                        line = locations.get(label, 1)
                        yield "avro:" + full, "declares_field", f"field:{path}#{full}.{label}", line
                        if typ := avro_type(item["type"]):
                            yield f"field:{path}#{full}.{label}", "declares_type", "type:" + typ, line


REGISTRY = {
    **dict.fromkeys(MANIFESTS, dependencies),
    ".avsc": avro_schema,
    "pom.xml": maven,
    "go.mod": go_module,
    "application.yml": spring_application,
    "application.yaml": spring_application,
    "bootstrap.yml": spring_application,
    "bootstrap.yaml": spring_application,
    ".js": javascript,
    ".mjs": javascript,
    ".cjs": javascript,
    ".jsx": javascript,
    ".tsx": compiled,
    ".graphql": schemas.graphql,
    ".graphqls": schemas.graphql,
    ".gql": schemas.graphql,
    ".sql": schemas.sql,
    ".kt": kotlin,
    ".proto": proto,
    "openapi.yml": openapi,
    "openapi.yaml": openapi,
    "openapi.json": openapi,
    ".py": python,
    ".md": markdown,
    ".java": compiled,
    ".ts": compiled,
    ".go": compiled,
    ".depvoyage.jsonl": manifest,
    ".incident.jsonl": lambda path, source: (),  # Indexed separately from static edges.
    "application.properties": properties,
    services.FILE: services.declarations,
    "CODEOWNERS": services.codeowners,
    **dict.fromkeys(services.CATALOG, services.backstage),
}


PROFILE_FILE = re.compile(r"application-([\w-]+)\.(yml|yaml|properties)")
SHARED_SPRING = re.compile(r"(?:^|/)src/main/resources/shared/([a-z][a-z0-9-]*)\.(?:ya?ml|properties)$")


def cloud_context(path, source, profile=None):
    from depvoyage.spring_links import shared_context

    return shared_context(path, source, profile)


def handler(path):
    if path.endswith((".yml", ".yaml", ".properties")) and SHARED_SPRING.search(path):
        if Path(path).name not in REGISTRY and not PROFILE_FILE.fullmatch(Path(path).name):
            return cloud_context
    if path.endswith((".yml", ".yaml")) and deployment.manifest(path) and Path(path).name not in REGISTRY:
        return deployment.read
    if path.endswith((".yml", ".yaml", ".properties")) and PROFILE_FILE.fullmatch(Path(path).name):
        return properties if path.endswith(".properties") else spring_application
    if HELM.search("/" + path):
        return schemas.helm
    named = next(
        (
            fn
            for suffix, fn in REGISTRY.items()
            if (path.endswith(suffix) if suffix.startswith(".") else Path(path).name == suffix)
        ),
        None,
    )
    if named is None and path.endswith((".yaml", ".yml", ".json")):
        if "asyncapi" in Path(path).name.lower():
            return schemas.asyncapi
        if SPECIFICATION.search("/" + path.lower()):
            return specification
    return named


HELM = re.compile(r"/(?:values[\w.-]*\.ya?ml|(?:charts?|helm)/(?:[^/]+/)*templates/[^/]+\.ya?ml)$")
SPECIFICATION = re.compile(
    r"/[^/]*(?:openapi|swagger)[^/]*$|/(?:openapi|swagger|api-specs?|specs|apis|contracts)/(?:[^/]+/)*[^/]+$"
)


def specification(path, source):
    """Identify a contract by its declared format, not its folder."""
    if re.search(r"""^\s*["']?asyncapi["']?\s*:""", source, re.M):
        return schemas.asyncapi(path, source)
    if re.search(r"""^\s*\{?\s*["']?openapi["']?\s*:""", source, re.M):
        return openapi(path, source)
    return []


def supported(path):
    return handler(path) is not None


def extract(path, source, regions=None, ports=None, flows=None, *, profile=None, route_hints=None):
    fn = handler(path)
    if fn is cloud_context:
        return list(fn(path, source, profile))
    if fn in (spring_application, properties):
        selected = PROFILE_FILE.fullmatch(Path(path).name)
        if selected and selected[1] != profile:
            return []
        return list(fn(path, source, profile))
    if fn is deployment.read:
        return fn(path, source, ports if ports is not None else [])
    if fn is python:
        return python(path, source, regions, ports, flows)
    if fn is go_module and ports is not None:
        from depvoyage.grpc_links import module

        module(path, source, ports)
    if fn is compiled:
        return list(fn(path, source, regions, flows, ports, route_hints))
    if fn is javascript:
        return list(fn(path, source, ports))
    if fn in (services.declarations, services.codeowners, services.backstage, schemas.helm):
        return fn(path, source, ports if ports is not None else [])
    return list(fn(path, source))
