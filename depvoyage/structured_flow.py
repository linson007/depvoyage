"""Shared structured statement subset for Tree-sitter Java, TypeScript and Go."""

import json
from collections import defaultdict

from depvoyage.flow import Unsupported, solve
from depvoyage.languages import field, text

FUNCTIONS = {"function_declaration", "method_declaration", "method_definition", "arrow_function"}
BLOCKS = {"block", "statement_list", "statement_block", "else_clause"}
DECLARATIONS = {"local_variable_declaration", "lexical_declaration", "variable_declaration"}
ASSIGNMENTS = {"assignment_statement", "short_var_declaration", "assignment_expression"}


def children(node):
    return [c for c in node.named_children if not c.is_extra]


def reads_of(node):
    if not node:
        return
    if node.type in FUNCTIONS | ASSIGNMENTS | {
        "func_literal",
        "lambda_expression",
        "function_expression",
        "update_expression",
        "augmented_assignment_expression",
        "assignment_pattern",
        "class_expression",
    }:
        raise Unsupported(node.type)
    if node.type == "identifier":
        yield text(node)
    for c in children(node):
        if c.type == "identifier" and c in (field(node, "name"), field(node, "field")):
            continue
        yield from reads_of(c)


def analyse(fn):
    start, end = fn.start_point.row + 1, fn.end_point.row + 1
    locations = {0: (end, "exit"), 1: (start, "entry")}
    edges = {0: {}}
    reads = defaultdict(set)
    writes = defaultdict(set)
    params = field(fn, "parameters") or field(fn, "parameter")
    if params:
        for p in [params] if params.type == "identifier" else children(params):
            names = (
                [p]
                if p.type == "identifier"
                else p.children_by_field_name("name") or p.children_by_field_name("pattern")
            )
            if any(n.type != "identifier" for n in names) or field(p, "value"):
                raise Unsupported("parameter")
            writes[1].update(text(n) for n in names)
    declared = set(writes[1])

    def block(node, after, loop=None):
        if node is None:
            return after
        kind = node.type
        if kind in BLOCKS:
            for child in reversed(children(node)):
                after = block(child, after, loop)
            return after
        if len(locations) >= 130:
            raise Unsupported("statement limit")
        n = len(locations)
        locations[n] = (node.start_point.row + 1, kind)
        edges[n] = {"next": after}
        value = node
        if kind in ("if_statement", "while_statement", "for_statement"):
            if field(node, "initializer") or field(node, "increment") or field(node, "update"):
                raise Unsupported("loop or branch initializer")
            value = field(node, "condition")
            if kind == "if_statement":
                if not value:
                    raise Unsupported(kind)
                edges[n] = {
                    "true": block(field(node, "consequence"), after, loop),
                    "false": block(field(node, "alternative"), after, loop),
                }
            else:
                body = field(node, "body")
                if not value and kind == "for_statement":
                    parts = [c for c in children(node) if c != body]
                    if len(parts) == 1 and parts[0].type not in ("for_clause", "range_clause"):
                        value = parts[0]
                if not value or not body:
                    raise Unsupported(kind)
                edges[n] = {"true": block(body, n, (n, after)), "false": after}
        elif kind in ("return_statement", "throw_statement"):
            edges[n] = {"exit": 0}
        elif kind in ("break_statement", "continue_statement") and loop and not children(node):
            edges[n] = {"jump": loop[int(kind == "break_statement")]}
        else:
            items = children(node)
            if kind == "expression_statement" and len(items) == 1:
                node = items[0]
                value = node
            if kind in DECLARATIONS or node.type in ASSIGNMENTS:
                if kind in DECLARATIONS:
                    decls = [c for c in items if c.type == "variable_declarator"]
                    if len(decls) != 1:
                        raise Unsupported("multiple declarations")
                    target, value = field(decls[0], "name"), field(decls[0], "value")
                else:
                    target, value = field(node, "left"), field(node, "right")
                    if target and target.type == "expression_list" and len(children(target)) == 1:
                        target = children(target)[0]
                    if field(node, "operator") and text(field(node, "operator")) not in ("=", ":="):
                        raise Unsupported("compound assignment")
                if not target or target.type != "identifier" or not value:
                    raise Unsupported("assignment")
                name = text(target)
                if kind in DECLARATIONS or kind == "short_var_declaration":
                    if name in declared:
                        raise Unsupported("shadowed local")
                    declared.add(name)
                writes[n].add(name)
            elif kind not in ("expression_statement", "empty_statement"):
                raise Unsupported(kind)
        reads[n].update(reads_of(value))
        return n

    body = field(fn, "body")
    if body.type not in BLOCKS:
        raise Unsupported("expression body")
    edges[1] = {"next": block(body, 0)}
    writes[0] = set()
    return solve(edges, writes, reads, locations)


def graphs(root):
    by_start = {}
    todo = [root]
    while todo:
        fn = todo.pop()
        todo.extend(fn.named_children)
        if fn.type not in FUNCTIONS or not field(fn, "body"):
            continue
        line, end = fn.start_point.row + 1, fn.end_point.row + 1
        name = text(field(fn, "name")) or "<anonymous>"
        if line in by_start:
            end = max(end, by_start[line][1])
            result = {"unsupported": "multiple functions on one line"}
            name = "<ambiguous>"
        else:
            try:
                result = analyse(fn)
            except (Unsupported, RecursionError) as exc:
                result = {"unsupported": str(exc)}
        data = json.dumps(result, separators=(",", ":"))
        if len(data) > 131072:
            data = '{"unsupported":"result limit"}'
        by_start[line] = (line, end, name, data)
    yield from by_start.values()
