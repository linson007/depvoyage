"""Optional Tree-sitter extractors. Match syntax, without executing builds."""

from functools import lru_cache
from pathlib import Path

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


@lru_cache(maxsize=3)
def parser(language):
    from tree_sitter import Language, Parser

    if language == "java":
        from tree_sitter_java import language as grammar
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
                            if text(field(arg, "key")) not in ("topics", "value", "path"):
                                continue
                            arg = field(arg, "value")
                        value = string(arg)
                        break
                    yield name, value, item.start_point.row + 1


def call(node):
    args = field(node, "arguments")
    first = next((arg for arg in args.named_children if arg.type != "comment"), None) if args else None
    value = string(first)
    if node.type == "method_invocation":
        method = text(field(node, "name"))
        owner = text(field(node, "object")).split(".")[-1]
        if owner == "kafkaTemplate" and method == "send":
            return "publishes", "topic", value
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
        if name == "fetch":
            return "calls_http", "url", value
        if name in ("http.Get", "http.Post", "http.PostForm") or name in {"axios." + v for v in VERBS}:
            return "calls_" + name.split(".")[1].lower().replace("form", ""), "url", value


def parse(path, source, regions=None, flows=None, ports=None):
    language = {".java": "java", ".go": "go", ".ts": "typescript"}[Path(path).suffix]
    tree = parser(language).parse(source.encode())
    if tree.root_node.has_error:
        raise SyntaxError(path)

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
                    if name == "KafkaListener":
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
            result = call(node)
            if result:
                rel, kind, value = result
                target = destination(path, kind, value)
                yield scope, rel, target or f"unresolved:{scope}:{line}", line
        for child in node.named_children:
            yield from visit(child, scope, base)

    return visit(tree.root_node, language + ":" + path)
