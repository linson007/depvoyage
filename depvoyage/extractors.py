"""Offline extractors emit (source, relation, target, line) facts."""

import ast
import json
import re
import symtable
from datetime import date, datetime
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage import deployment, flow
from depvoyage.contracts import openapi
from depvoyage.java_context import maven
from depvoyage.py_links import bindings, local_versions, resolved_loops
from depvoyage.regions import python_regions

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

    def integration(self, node):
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
            target = destination(self.path, "topic", value)
            relation = "publishes" if method == "publish" else "consumes"
        elif method in VERBS and owner in {"requests", "httpx", "client"}:
            target = destination(self.path, "url", literal(node, "url"))
            relation = "calls_" + method
        elif method in VERBS and owner in {"app", "router"}:
            route = literal(node, "path")
            target = "route:" + method.upper() + " " + route if route else None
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

    def __init__(self, path, tree, versions, unreachable, loops, nested_locals):
        self.nested_locals = nested_locals
        self.loops = loops
        self.unreachable = unreachable
        self.versions = versions
        super().__init__(path)
        self.path = path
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
    visitor = PythonGraph(path, tree, versions, unreachable, loops, nested_locals)
    visitor.visit(tree)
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
        match = re.fullmatch(r"\s*([\w.-]+[._](topic|url))\s*=\s*(\S+)\s*", line, re.IGNORECASE)
        if match:
            target = destination(path, match[2].lower(), match[3])
            if target or profile:
                yield config(path, match[1]), "resolves_to", target or f"unresolved:{path}:{n}", n


HTTP_METHODS = ("GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS", "TRACE", "CONNECT")


def manifest(path, source):
    """Explicit, one-record-per-line facts. Never accept arbitrary SQL or code."""
    for n, line in enumerate(source.split("\n"), 1):
        if not line.strip():
            continue
        row = json.loads(line)
        if not isinstance(row, dict):
            raise json.JSONDecodeError("Expected an object", line, 0)
        src, rel, dst = (row.get(k) for k in ("source", "relation", "target"))
        if rel not in (
            "implements",
            "alias",
            "observed_call",
            "declared_call",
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
        if rel == "observed_call":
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


def compiled(path, source, regions=None, flows=None, ports=None):
    from depvoyage.languages import parse

    return parse(path, source, regions, flows, ports)


def javascript(path, source):
    from depvoyage.grpc_links import javascript as registrations

    return registrations(path, source)


def proto(path, source):
    from depvoyage.grpc_links import proto as declarations

    return declarations(path, source)


def spring_application(path, source, profile=None):
    from depvoyage.spring_links import application

    return application(path, source, profile)


def go_module(path, source):
    # Invalidation input to the Go compiler. No unscoped graph links.
    return []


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


REGISTRY = {
    ".avsc": avro_schema,
    "pom.xml": maven,
    "go.mod": go_module,
    "application.yml": spring_application,
    "application.yaml": spring_application,
    ".js": javascript,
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
}


PROFILE_FILE = re.compile(r"application-([\w-]+)\.(yml|yaml|properties)")


def handler(path):
    if path.endswith((".yml", ".yaml")) and deployment.manifest(path) and Path(path).name not in REGISTRY:
        return deployment.read
    if path.endswith((".yml", ".yaml", ".properties")) and PROFILE_FILE.fullmatch(Path(path).name):
        return properties if path.endswith(".properties") else spring_application
    return next(
        (
            fn
            for suffix, fn in REGISTRY.items()
            if (path.endswith(suffix) if suffix.startswith(".") else Path(path).name == suffix)
        ),
        None,
    )


def supported(path):
    return handler(path) is not None


def extract(path, source, regions=None, ports=None, flows=None, *, profile=None):
    fn = handler(path)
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
        return list(fn(path, source, regions, flows, ports))
    return list(fn(path, source))
