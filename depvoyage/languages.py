"""Optional Tree-sitter extractors. Match syntax, without executing builds."""

from pathlib import Path
from threading import local

from depvoyage.contracts import operation
from depvoyage.extractors import VERBS, destination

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


def annotations(node):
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
                    for arg in args.named_children if args else []:
                        if arg.type == "element_value_pair":
                            if text(field(arg, "key")) not in ("topics", "queues", "value", "path"):
                                continue
                            arg = field(arg, "value")
                        value = string(arg)
                        break
                    yield name, value, item.start_point.row + 1


def call(node, publishers):
    args = field(node, "arguments")
    first = next((arg for arg in args.named_children if arg.type != "comment"), None) if args else None
    value = string(first)
    if node.type == "method_invocation":
        method = text(field(node, "name"))
        owner = text(field(node, "object")).split(".")[-1]
        if owner in publishers and method == "send":
            return "publishes", "topic", value
        if owner == "restTemplate" and method == "exchange" and len(args.named_children) > 1:
            verb = text(args.named_children[1]).removeprefix("HttpMethod.").lower()
            return "calls_" + (verb if verb in VERBS else "http"), "url", value
        if owner == "restTemplate" and method in (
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
                    string(field(pair, "value"))
                    for pair in first.named_children
                    if text(field(pair, "key")) == "topic"
                ),
                None,
            )
            return ("publishes" if name == "producer.send" else "consumes"), "topic", value
        if name in ("axios", "axios.request") and first and first.type == "object":
            fields = {
                text(field(pair, "key")).strip("'\""): string(field(pair, "value"))
                for pair in first.named_children
                if pair.type == "pair"
            }
            verb = (fields.get("method", "get") or "").lower()
            return "calls_" + (verb if verb in VERBS else "http"), "url", fields.get("url")
        if name in ("http.NewRequest", "http.NewRequestWithContext"):
            parts = args.named_children[int(name.endswith("WithContext")) :]
            if len(parts) >= 2:
                verb = (string(parts[0]) or text(parts[0]).removeprefix("http.Method")).lower()
                return "calls_" + (verb if verb in VERBS else "http"), "url", string(parts[1])
        if name == "fetch":
            return "calls_http", "url", value
        if name in ("http.Get", "http.Post", "http.PostForm") or name in {"axios." + v for v in VERBS}:
            return "calls_" + name.split(".")[1].lower().replace("form", ""), "url", value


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


def parse(path, source, regions=None, flows=None, ports=None):
    language = {
        ".java": "java",
        ".go": "go",
        ".ts": "typescript",
        ".tsx": "tsx",
        ".js": "typescript",
        ".mjs": "typescript",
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

    publishers = {"kafkaTemplate", "streamBridge"}
    if language == "java":
        from depvoyage.grpc_links import nodes

        for decl in nodes(
            tree.root_node, "field_declaration", "local_variable_declaration", "formal_parameter"
        ):
            if text(field(decl, "type")).split("<")[0].split(".")[-1] in ("KafkaTemplate", "StreamBridge"):
                publishers.add(text(field(decl, "name")))
                publishers.update(
                    text(field(v, "name")) for v in decl.named_children if v.type == "variable_declarator"
                )

    def visit(node, scope, base=""):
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
                for name, value, n in annotations(node):
                    if name == "RequestMapping" and node.type == "class_declaration":
                        base = value
                    if name == "Override" and node.type == "method_declaration":
                        enclosing = node.parent.parent
                        if enclosing and enclosing.type == "class_declaration":
                            interfaces = field(enclosing, "interfaces")
                            if interfaces and any(
                                part.rstrip(",").endswith("Api") for part in text(interfaces).split()
                            ):
                                yield operation(path, text(field(node, "name"))), "implemented_by", scope, n
                    if name in ("KafkaListener", "RabbitListener"):
                        target = destination(path, "topic", value)
                        yield scope, "consumes", target or f"unresolved:{scope}:{n}", n
                    if name.endswith("Mapping") and name[:-7].lower() in VERBS:
                        from depvoyage.spring_links import feign

                        client = feign(node, name[:-7].upper(), value)
                        if client is not None:
                            yield scope, "feign_calls", client or f"unresolved:{scope}:{n}", n
                            continue
                        target = None
                        if base is not None and value is not None and "$" not in base + value:
                            route = base.rstrip("/") + "/" + value.lstrip("/") if value else base
                            target = "route:" + name[:-7].upper() + " /" + route.lstrip("/")
                        yield scope, "handles", target or f"unresolved:{scope}:{n}", n
        elif node.type in ("method_invocation", "call_expression"):
            if language == "java" and text(field(node, "name")) == "uri":
                from depvoyage.spring_links import webclient

                for target, location in webclient(node):
                    yield scope, "webclient_calls", target, location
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
            result = call(node, publishers)
            if result:
                rel, kind, value = result
                target = destination(path, kind, value)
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
            yield from visit(child, scope, base)

    return visit(tree.root_node, language + ":" + path)


def kotlin(path, source):
    """Literal Spring annotations and common client calls in Kotlin source."""
    import re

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
                        r'@(\w+)\(\s*(?:(?:value|path|topics|queues)\s*=\s*)?(?:\[\s*)?"([^"$\\\\]*)"\s*\]?\s*\)',
                        text(annotation),
                    )
                    if not match:
                        continue
                    name, value = match.groups()
                    if name == "RequestMapping" and node.type == "class_declaration":
                        prefix = value.rstrip("/")
                    elif name in ("KafkaListener", "RabbitListener"):
                        yield (
                            owner,
                            "consumes",
                            destination(path, "topic", value) or f"unresolved:{owner}:{line}",
                            line,
                        )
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
