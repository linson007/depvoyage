"""Optional Tree-sitter extractors. Match syntax, without executing builds."""

import re
from pathlib import Path
from threading import local

from depvoyage.contracts import operation
from depvoyage.test_selection import JAVA_TEST_METHODS
from depvoyage import values
from depvoyage.extractors import VERBS, constants, destination, http_target, topic_target

REGION_TYPES = {
    "class_declaration": "class",
    "method_declaration": "method",
    "method_definition": "method",
    "function_declaration": "function",
    "arrow_function": "function",
    "if_statement": "if",
    "else_clause": "else",
    "for_statement": "loop",
    "while_statement": "loop",
    "try_statement": "try",
}


_parsers = local()


def parser(language):
    # Independent workspaces can parse on different dashboard threads.
    cache = _parsers.__dict__
    if language not in cache:
        cache[language] = make_parser(language)
    return cache[language]


def make_parser(language):
    from tree_sitter import Language, Parser

    if language == "java":
        from tree_sitter_java import language as grammar
    elif language == "kotlin":
        from tree_sitter_kotlin import language as grammar
    elif language == "tsx":
        from tree_sitter_typescript import language_tsx as grammar
    elif language == "typescript":
        from tree_sitter_typescript import language_typescript as grammar
    else:
        from tree_sitter_go import language as grammar
    return Parser(Language(grammar()))


def text(node):
    return node.text.decode() if node else ""


def field(node, key):
    return node.child_by_field_name(key)


def string(node):
    if node and node.type in ("string", "string_literal", "interpreted_string_literal", "raw_string_literal"):
        value = text(node)
        if "\\" not in value and len(value) >= 2 and not value.startswith('"""'):
            return value[1:-1]


LISTENERS = ("KafkaListener", "RabbitListener")


def annotations(node, evaluate=string, route_hints=None):
    for child in node.named_children:
        if child.type == "modifiers":
            for item in child.named_children:
                if item.type in ("annotation", "marker_annotation"):
                    args = field(item, "arguments")
                    name = text(field(item, "name"))
                    value = "" if name.endswith("Mapping") and (not args or not args.named_children) else None
                    if name == "RequestMapping" and node.type == "method_declaration" and args:
                        methods = [
                            text(field(a, "value"))
                            for a in args.named_children
                            if a.type == "element_value_pair" and text(field(a, "key")) == "method"
                        ]
                        if len(methods) == 1 and methods[0] in {"RequestMethod." + v.upper() for v in VERBS}:
                            name = methods[0].split(".")[1].title() + "Mapping"
                    items = []
                    for arg in args.named_children if args else []:
                        if arg.type == "element_value_pair":
                            allowed = ("name",) if name == "Table" else ("topics", "queues", "value", "path")
                            if text(field(arg, "key")) not in allowed:
                                continue
                            arg = field(arg, "value")
                        items = arg.named_children if arg.type == "element_value_array_initializer" else [arg]
                        items = [entry for entry in items if "comment" not in entry.type]
                        break
                    line = item.start_point.row + 1
                    if route_hints and name.rpartition(".")[2] == "Path" and item.start_byte in route_hints:
                        yield name, route_hints[item.start_byte], line
                        continue
                    if len(items) > 1 and name == "RequestMapping" and node.type == "class_declaration":
                        items = [None]
                    if not items:
                        # A method-only RequestMapping and e.g. @GetMapping(produces=...)
                        # inherit the class path. An explicit unresolvable path does not.
                        yield name, "" if name.endswith("Mapping") else value, line
                    for entry in items:
                        value = evaluate(entry) if entry else None
                        yield name, None if value and values.UNKNOWN in value else value, line


REST_PACKAGES = {"jakarta.ws.rs", "javax.ws.rs"}
REST_VERBS = {"GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS"}


def rest_imports(root):
    imports = {}
    wildcards = set()
    for node in root.named_children:
        if node.type == "import_declaration":
            package, _, name = text(node).split(None, 1)[-1].rstrip(";").strip().rpartition(".")
            if name == "*":
                wildcards.add(package)
            else:
                imports[name] = package
        elif node.type in {"annotation_type_declaration", "class_declaration", "interface_declaration"}:
            imports[text(field(node, "name"))] = ""
    if len(wildcards) == 1 and wildcards <= REST_PACKAGES:
        package = wildcards.pop()
        for name in REST_VERBS | {"Path"}:
            imports.setdefault(name, package)
    return imports


def rest_annotations(items, imports):
    for name, value, line in items:
        package, _, short = name.rpartition(".")
        if (package or imports.get(short)) in REST_PACKAGES:
            yield short, value, line


def resource_route(scope, prefix, items):
    methods = [(verb, line) for verb, _, line in items if verb in REST_VERBS]
    if not methods:
        return
    verb, line = methods[0]
    suffix = next((value for name, value, _ in items if name == "Path"), "")
    if len(methods) != 1 or prefix is None or suffix is None or "$" in prefix + suffix:
        yield scope, "handles", f"unresolved:{scope}:{line}", line
        return
    route = "/".join(part.strip("/") for part in (prefix, suffix) if part.strip("/"))
    yield scope, "handles", f"route:{verb} /{route}", line


def request_verb(options, evaluate):
    """A literal options object without a method uses GET."""
    if options is None:
        return "get"
    if options.type != "object" or any(c.type == "spread_element" for c in options.named_children):
        return "http"
    for pair in options.named_children:
        if text(field(pair, "key")).strip("'\"") == "method" or text(pair) == "method":
            verb = (evaluate(field(pair, "value")) or "").lower() if pair.type == "pair" else ""
            return verb if verb in VERBS else "http"
    return "get"


def call(node, publishers, clients, evaluate, bases):
    args = field(node, "arguments")
    first = next((arg for arg in args.named_children if arg.type != "comment"), None) if args else None
    value = evaluate(first)
    if node.type == "method_invocation":
        method = text(field(node, "name"))
        owner = text(field(node, "object")).split(".")[-1]
        if owner in publishers and method == "send":
            return "publishes", "topic", value
        if owner in clients and method == "exchange" and len(args.named_children) > 1:
            verb = text(args.named_children[1]).removeprefix("HttpMethod.").lower()
            return "calls_" + (verb if verb in VERBS else "http"), "url", value
        if owner in clients and method in (
            "getForObject",
            "getForEntity",
            "postForObject",
            "postForEntity",
            "put",
            "delete",
        ):
            return "calls_" + method.split("For")[0], "url", value
    else:
        name = text(field(node, "function"))
        if name in ("producer.send", "consumer.subscribe") and first and first.type == "object":
            value = next(
                (
                    evaluate(field(pair, "value"))
                    for pair in first.named_children
                    if text(field(pair, "key")) == "topic"
                ),
                None,
            )
            return ("publishes" if name == "producer.send" else "consumes"), "topic", value
        if name in ("axios", "axios.request") and first and first.type == "object":
            fields = {
                text(field(pair, "key")).strip("'\""): evaluate(field(pair, "value"))
                for pair in first.named_children
                if pair.type == "pair"
            }
            verb = (fields.get("method", "get") or "").lower()
            return "calls_" + (verb if verb in VERBS else "http"), "url", fields.get("url")
        if name in ("http.NewRequest", "http.NewRequestWithContext"):
            parts = args.named_children[int(name.endswith("WithContext")) :]
            if len(parts) >= 2:
                verb = (string(parts[0]) or text(parts[0]).removeprefix("http.Method")).lower()
                return "calls_" + (verb if verb in VERBS else "http"), "url", evaluate(parts[1])
        if name == "fetch":
            options = [a for a in args.named_children if a.type != "comment"][1:2]
            return "calls_" + request_verb(options[0] if options else None, evaluate), "url", value
        owner, _, method = name.rpartition(".")
        if owner in bases and method in VERBS and value and value.startswith("/"):
            return "calls_" + method, "url", (evaluate(bases[owner]) or values.UNKNOWN).rstrip("/") + value
        if owner in ("this.http", "this.httpService", "httpService") and method in VERBS and value:
            return "calls_" + method, "url", value
        if name in ("http.Get", "http.Post", "http.PostForm") or name in {"axios." + v for v in VERBS}:
            return "calls_" + name.split(".")[1].lower().replace("form", ""), "url", value


class Web:
    """Express, Fastify, NestJS and Go router declarations visible in one file."""

    ROUTERS = {"express", "express.Router", "Router", "fastify", "Fastify"}
    GO = {
        "mux.NewRouter",
        "chi.NewRouter",
        "gin.Default",
        "gin.New",
        "echo.New",
        "http.NewServeMux",
        "fiber.New",
    }

    def __init__(self, path, language, root, evaluate, ports):
        from depvoyage.grpc_links import nodes

        self.path, self.language, self.evaluate, self.ports = path, language, evaluate, ports
        self.active = language != "java"
        self.bases = {}
        self.routers = {}
        if not self.active:
            return
        if language != "go":
            self.routers = {"app": "", "router": ""}
        imported = {}
        self.names = {}
        for node in nodes(
            root,
            "variable_declarator",
            "short_var_declaration",
            "import_statement",
            "function_declaration",
            "public_field_definition",
        ):
            if node.type == "import_statement":
                source = string(field(node, "source"))
                for name in nodes(node, "identifier"):
                    imported[text(name)] = source
                continue
            if node.type == "function_declaration":
                self.names[text(field(node, "name"))] = True
                continue
            if node.type == "short_var_declaration":
                left, right = field(node, "left").named_children, field(node, "right").named_children
                pairs = [(text(left[0]), right[0])] if len(right) == 1 else []
            else:
                name = text(field(node, "name"))
                if node.type == "public_field_definition":
                    name = "this." + name
                pairs = [(name, field(node, "value"))]
            for name, value in pairs:
                if not value:
                    continue
                if value.type in ("arrow_function", "function_expression"):
                    self.names[name] = True
                while value.type == "await_expression":
                    value = value.named_children[0]
                if value.type != "call_expression":
                    continue
                target = text(field(value, "function"))
                args = field(value, "arguments")
                args = args.named_children if args and args.type != "template_string" else []
                if target in self.ROUTERS or target in self.GO:
                    self.routers[name] = ""
                elif target == "axios.create" and args and args[0].type == "object":
                    self.bases[name] = next(
                        (
                            field(pair, "value")
                            for pair in args[0].named_children
                            if text(field(pair, "key")).strip("'\"") == "baseURL"
                        ),
                        None,
                    )
                elif target == "require" and args:
                    imported[name] = string(args[0])
                elif language == "go" and target.endswith(".Group") and args:
                    parent, prefix = target[:-6], evaluate(args[0])
                    if self.routers.get(parent) is not None:
                        known = prefix is not None and values.UNKNOWN not in prefix
                        self.routers[name] = self.routers[parent] + prefix.rstrip("/") if known else None
        for node in nodes(root, "call_expression") if language != "go" else ():
            target = text(field(node, "function"))
            owner, _, method = target.rpartition(".")
            if method != "use" or owner not in self.routers:
                continue
            args = [a for a in field(node, "arguments").named_children if a.type != "comment"]
            prefix = evaluate(args[0]) if len(args) > 1 else ""
            if prefix is None or values.UNKNOWN in prefix or not (prefix == "" or prefix.startswith("/")):
                continue
            for arg in args[1:] or args:
                name = text(arg)
                if name in self.routers and name not in imported:
                    self.routers[name] = prefix.rstrip("/")
                elif (source := imported.get(name) or self.required(arg)) and source.startswith("."):
                    self.mount(source, prefix.rstrip("/"), node.start_point.row + 1)

    @staticmethod
    def required(node):
        if node.type == "call_expression" and text(field(node, "function")) == "require":
            args = field(node, "arguments").named_children
            return string(args[0]) if args else None

    def mount(self, source, prefix, line):
        """Record the relative module that receives an Express prefix."""
        parts = self.path.split("/")[:-1]
        for part in source.split("/"):
            if part == "..":
                if not parts:
                    return
                parts.pop()
            elif part != ".":
                parts.append(part)
        module = re.sub(r"\.(?:[mc]?[jt]sx?)$", "", "/".join(parts))
        if self.ports is not None and prefix:
            self.ports.append((module, "svc_mount", prefix, line))

    def owner(self, args, scope):
        prefix = ("go:" if self.language == "go" else "typescript:") + self.path + "."
        last = args[-1]
        return (
            prefix + text(last)
            if last.type == "identifier" and (self.language == "go" or text(last) in self.names)
            else scope
        )

    def route(self, node, scope):
        target = text(field(node, "function"))
        owner, _, method = target.rpartition(".")
        if owner not in self.routers or not field(node, "arguments"):
            return
        args = [a for a in field(node, "arguments").named_children if a.type != "comment"]
        prefix = self.routers[owner]
        verbs = ()
        if self.language != "go":
            if method in VERBS and len(args) > 1:
                verbs = (method.upper(),)
        elif method in ("HandleFunc", "Handle") and owner != "http":
            # Gorilla adds the verb on the enclosing call.
            verbs = ("ANY",)
            outer = node.parent
            if outer and outer.type == "selector_expression" and text(field(outer, "field")) == "Methods":
                listed = field(outer.parent, "arguments").named_children
                verbs = [(string(a) or text(a).removeprefix("http.Method")).upper() for a in listed]
                verbs = [v for v in verbs if v.lower() in VERBS]
        elif method in {v.upper() for v in VERBS} | {v.title() for v in VERBS} and len(args) > 1:
            verbs = (method.upper(),)
        if not verbs or not args:
            return
        line = node.start_point.row + 1
        value = self.evaluate(args[0])
        if self.language == "go" and value and " " in value:
            verb, _, value = value.partition(" ")
            verbs = (verb,)
        scope = self.owner(args, scope)
        if prefix is None or value is None or values.UNKNOWN in value or not value.startswith("/"):
            yield scope, "handles", f"unresolved:{scope}:{line}", line
            return
        for verb in verbs:
            yield scope, "handles", f"route:{verb} {(prefix + value).rstrip('/') or '/'}", line

    def controller(self, node, scope):
        """NestJS decorators precede methods and can sit on the enclosing export."""
        if self.language == "go" or node.type != "method_definition":
            return
        holder = node.parent.parent
        prefix = None
        for item in [*holder.named_children, *(holder.parent.named_children if holder.parent else [])]:
            if item.type == "decorator" and item.start_byte <= holder.start_byte + len(holder.text):
                name, args = self.decorator(item)
                if name == "Controller":
                    prefix = self.path_value(args)
                    break
        previous = node.prev_named_sibling
        while previous and previous.type in ("decorator", "comment"):
            if previous.type == "decorator":
                name, args = self.decorator(previous)
                line = previous.start_point.row + 1
                if name in ("EventPattern", "MessagePattern"):
                    value = self.evaluate(args[0]) if args else None
                    target = topic_target(self.path, scope, "consumes", value, line, self.ports)
                    yield scope, "consumes", target or f"unresolved:{scope}:{line}", line
                elif name.lower() in VERBS and name[:1].isupper() and prefix is not None:
                    value = self.path_value(args)
                    route = "/" + "/".join(p.strip("/") for p in (prefix, value or "") if p.strip("/"))
                    target = f"route:{name.upper()} {route}" if value is not None else None
                    yield scope, "handles", target or f"unresolved:{scope}:{line}", line
            previous = previous.prev_named_sibling

    def decorator(self, node):
        value = node.named_children[0]
        if value.type != "call_expression":
            return text(value), []
        return text(field(value, "function")), field(value, "arguments").named_children

    def path_value(self, args):
        if not args:
            return ""
        arg = args[0]
        if arg.type == "object":
            arg = next(
                (field(p, "value") for p in arg.named_children if text(field(p, "key")) == "path"), None
            )
        value = self.evaluate(arg)
        return None if value is None or "$" in value or values.UNKNOWN in value else value


def java_test_bindings(node, ports):
    """Keep annotation names and locations, never annotation argument text."""
    for modifiers in node.named_children:
        if modifiers.type != "modifiers":
            continue
        for annotation in modifiers.named_children:
            if annotation.type not in ("annotation", "marker_annotation"):
                continue
            name = text(field(annotation, "name")).split(".")[-1]
            line = annotation.start_point.row + 1
            if node.type == "method_declaration" and name in JAVA_TEST_METHODS:
                ports.append((name, "java_test", text(field(node, "name")), line))
            if node.type != "class_declaration" or name not in ("WebMvcTest", "WebFluxTest"):
                continue
            args = field(annotation, "arguments")
            for arg in args.named_children if args else ():
                if arg.type == "element_value_pair":
                    if text(field(arg, "key")) not in ("controllers", "value"):
                        continue
                    arg = field(arg, "value")
                for item in arg.named_children if arg.type == "element_value_array_initializer" else [arg]:
                    if item.type == "class_literal":
                        target = text(item).removesuffix(".class").split(".")[-1]
                        if target.isidentifier():
                            ports.append((target, "java_test_target", name, line))


def check_syntax(path, tree):
    if tree.root_node.has_error:
        node = tree.root_node
        while not (node.is_error or node.is_missing):
            child = next((c for c in node.children if c.has_error or c.is_missing), None)
            if child is None:
                break
            node = child
        raise SyntaxError(
            "Invalid syntax", (path, node.start_point.row + 1, node.start_point.column + 1, None)
        )


def parse(path, source, regions=None, flows=None, ports=None, route_hints=None):
    language = {
        ".java": "java",
        ".go": "go",
        ".ts": "typescript",
        ".tsx": "tsx",
        ".js": "typescript",
        ".mjs": "typescript",
        ".cjs": "typescript",
        ".jsx": "tsx",
    }[Path(path).suffix]
    tree = parser(language).parse(source.encode())
    check_syntax(path, tree)

    if (
        language == "go"
        and ports is not None
        and any(key in source for key in ("Client", "Server", "FullMethodName", "context.Context"))
    ):
        from depvoyage.grpc_links import go

        go(path, tree.root_node, ports)

    if (
        language == "go"
        and ports is not None
        and any(key in source for key in ("Endpoint", "func New", "func ("))
    ):
        from depvoyage.go_http import extract as go_routes

        go_routes(path, tree.root_node, ports)

    if flows is not None:
        from depvoyage.structured_flow import graphs

        flows.extend(graphs(tree.root_node))

    # Resolve visible expressions. Java client destinations also allow two exhaustive arms.
    resolver = values.Values(language, tree.root_node)
    evaluate = resolver.evaluate
    if ports is not None:
        constants(path, resolver.exported(path), ports)
    web = Web(path, language, tree.root_node, evaluate, ports)

    rest = rest_imports(tree.root_node) if language == "java" else {}
    if route_hints and not source.isascii():
        # javac uses UTF-16 offsets, Tree-sitter uses UTF-8 byte offsets.
        raw = source.encode("utf-16-le")
        route_hints = {
            len(raw[: offset * 2].decode("utf-16-le").encode()): value
            for offset, value in route_hints.items()
        }
    clients = {"restTemplate"}
    publishers = {"kafkaTemplate", "streamBridge"}
    if language == "java":
        from depvoyage.grpc_links import nodes

        for decl in nodes(
            tree.root_node, "field_declaration", "local_variable_declaration", "formal_parameter"
        ):
            kind = text(field(decl, "type")).split("<")[0].split(".")[-1]
            if kind in ("KafkaTemplate", "StreamBridge", "RestTemplate"):
                names = clients if kind == "RestTemplate" else publishers
                names.add(text(field(decl, "name")))
                names.update(
                    text(field(v, "name")) for v in decl.named_children if v.type == "variable_declarator"
                )

    def visit(node, scope, base="", resource=False):
        line = node.start_point.row + 1
        if regions is not None:
            kind = REGION_TYPES.get(node.type)
            if kind:
                name = text(field(node, "name"))
                regions.append((line, node.end_point.row + 1, kind, name))
        if node.type in (
            "class_declaration",
            "method_declaration",
            "function_declaration",
            "method_definition",
            "variable_declarator",
        ):
            scope += "." + text(field(node, "name"))
            if language == "java":
                if ports is not None:
                    java_test_bindings(node, ports)
                items = list(annotations(node, evaluate, route_hints))
                if node.type == "class_declaration":
                    resource = next((v for k, v, _ in rest_annotations(items, rest) if k == "Path"), False)
                elif (
                    node.type == "method_declaration"
                    and resource is not False
                    and node.parent.parent.type == "class_declaration"
                ):
                    yield from resource_route(scope, resource, list(rest_annotations(items, rest)))
                    resource = False
                for name, value, n in items:
                    if name == "RequestMapping" and node.type == "class_declaration":
                        base = value
                    if name == "Table" and node.type == "class_declaration" and value:
                        if re.fullmatch(r"\w+", value):
                            yield scope, "writes_table", "table:" + value.lower(), n
                    if name == "Override" and node.type == "method_declaration":
                        enclosing = node.parent.parent
                        if enclosing and enclosing.type == "class_declaration":
                            interfaces = field(enclosing, "interfaces")
                            if interfaces and any(
                                part.rstrip(",").endswith("Api") for part in text(interfaces).split()
                            ):
                                yield operation(path, text(field(node, "name"))), "implemented_by", scope, n
                    if name in LISTENERS:
                        target = topic_target(path, scope, "consumes", value, n, ports)
                        yield scope, "consumes", target or f"unresolved:{scope}:{n}", n
                    if name.endswith("Mapping") and name[:-7].lower() in VERBS:
                        from depvoyage.spring_links import feign

                        client = feign(node, name[:-7].upper(), value, path, scope, n, ports)
                        if client is not None:
                            yield scope, "feign_calls", client or f"unresolved:{scope}:{n}", n
                            continue
                        target = None
                        if base is not None and value is not None and "$" not in base + value:
                            route = base.rstrip("/") + "/" + value.lstrip("/") if value else base
                            target = "route:" + name[:-7].upper() + " /" + route.lstrip("/")
                        yield scope, "handles", target or f"unresolved:{scope}:{n}", n
            if web.active:
                yield from web.controller(node, scope)
        elif node.type in ("method_invocation", "call_expression"):
            if web.active:
                yield from web.route(node, scope)
            if language == "java" and text(field(node, "name")) == "uri":
                from depvoyage.spring_links import client_target, webclient

                for verb, address, location, default_line in webclient(node, resolver):
                    target = client_target(path, scope, verb, address, location, ports)
                    if target and default_line and ports is not None:
                        ports.append((str(location), "java_default", scope, default_line))
                    yield scope, "webclient_calls", target or f"unresolved:{scope}:{location}", location
            if language == "go" and text(field(node, "function")) in ("http.HandleFunc", "mux.HandleFunc"):
                args = field(node, "arguments").named_children
                pattern = string(args[0]) if args else None
                if pattern and len(args) == 2:
                    verb, sep, route = pattern.partition(" ")
                    if not sep:
                        verb, route = "ANY", pattern
                    if route.startswith("/"):
                        owner = "go:" + path + "." + text(args[1]) if args[1].type == "identifier" else scope
                        yield owner, "handles", f"route:{verb} {route}", line
            body = field(node, "arguments")
            if body and body.type == "template_string":
                if text(field(node, "function")) in ("gql", "graphql"):
                    from depvoyage.schemas import graphql

                    document = re.sub(r"\$\{[^{}]*\}", " ", text(body)[1:-1])
                    yield from graphql(path, document, scope, body.start_point.row + 1)
                result = None
            else:
                result = call(node, publishers, clients, evaluate, web.bases)
            if result:
                rel, kind, value = result
                choices = ()
                if language == "java" and body and (value is None or value.startswith(values.UNKNOWN)):
                    first = next((arg for arg in body.named_children if "comment" not in arg.type), None)
                    choices = resolver.java_choices(first)
                    if choices and ports is not None:
                        ports.append((str(line), "java_choice", scope, line))
                    if not choices and kind == "url" and (forwarded := resolver.forwarded_url(first)):
                        value, caller_line = forwarded
                        if ports is not None:
                            ports.append((str(line), "java_forwarded", scope, caller_line))
                for candidate in choices or (value,):
                    if kind == "topic":
                        target = topic_target(path, scope, rel, candidate, line, ports)
                    else:
                        target = http_target(path, scope, rel[6:].upper(), candidate, line, ports)
                    yield scope, rel, target or f"unresolved:{scope}:{line}", line
        elif (
            language == "go"
            and node.type == "composite_literal"
            and "github.com/segmentio/kafka-go" in source
        ):
            kind = text(field(node, "type"))
            if kind in ("kafka.ReaderConfig", "kafka.Writer", "kafka.WriterConfig", "kafka.Message"):
                for pair in field(node, "body").named_children:
                    if pair.type == "keyed_element" and text(field(pair, "key")) == "Topic":
                        value = field(pair, "value")
                        topic = string(value.named_children[0]) if value.named_children else None
                        n = pair.start_point.row + 1
                        yield (
                            scope,
                            "consumes" if kind == "kafka.ReaderConfig" else "publishes",
                            destination(path, "topic", topic) or f"unresolved:{scope}:{n}",
                            n,
                        )
        for child in node.named_children:
            yield from visit(child, scope, base, resource)

    return visit(tree.root_node, language + ":" + path)


def kotlin(path, source):
    """Literal Spring annotations and common client calls in Kotlin source."""
    tree = parser("kotlin").parse(source.encode())
    check_syntax(path, tree)

    def visit(node, owner, prefix):
        if node.type in ("class_declaration", "function_declaration"):
            owner += "." + text(field(node, "name"))
            for modifiers in node.named_children:
                if modifiers.type != "modifiers":
                    continue
                for annotation in modifiers.named_children:
                    line = annotation.start_point.row + 1
                    match = re.fullmatch(
                        r'@(\w+)\(\s*(?:(?:value|path|topics|queues)\s*=\s*)?(?:\[\s*)?("[^"$\\\\]*"(?:\s*,\s*"[^"$\\\\]*")*)\s*\]?\s*\)',
                        text(annotation),
                    )
                    if not match:
                        continue
                    name = match[1]
                    listed = re.findall(r'"([^"]*)"', match[2])
                    value = listed[0]
                    if name in LISTENERS:
                        for topic in listed:
                            yield (
                                owner,
                                "consumes",
                                destination(path, "topic", topic) or f"unresolved:{owner}:{line}",
                                line,
                            )
                    elif len(listed) > 1:
                        continue
                    elif name == "RequestMapping" and node.type == "class_declaration":
                        prefix = value.rstrip("/")
                    elif name.endswith("Mapping") and name[:-7].lower() in VERBS:
                        yield (
                            owner,
                            "handles",
                            f"route:{name[:-7].upper()} {prefix}/" + value.lstrip("/"),
                            line,
                        )
        if node.type == "call_expression" and node.named_children:
            name = text(node.named_children[0])
            args = next((c for c in node.named_children if c.type == "value_arguments"), None)
            if args and args.named_children:
                arg = args.named_children[0]
                value = string(arg.named_children[-1]) if arg.named_children else None
                if value and "$" in value:
                    value = None
                line = node.start_point.row + 1
                if name in ("kafkaTemplate.send", "streamBridge.send"):
                    yield (
                        owner,
                        "publishes",
                        destination(path, "topic", value) or f"unresolved:{owner}:{line}",
                        line,
                    )
                elif name in {"client." + v for v in VERBS} or name in (
                    "restTemplate.getForObject",
                    "restTemplate.postForEntity",
                ):
                    verb = name.split(".")[1].split("For")[0]
                    yield (
                        owner,
                        "calls_" + verb,
                        destination(path, "url", value) or f"unresolved:{owner}:{line}",
                        line,
                    )
        for child in node.named_children:
            yield from visit(child, owner, prefix)

    yield from visit(tree.root_node, "kotlin:" + path, "")
