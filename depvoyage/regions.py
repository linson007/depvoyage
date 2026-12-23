"""Structural source intervals for explaining bounded graph slices."""

import ast


def python_regions(tree):
    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            kind = "class" if isinstance(node, ast.ClassDef) else "function"
            start = min([node.lineno] + [item.lineno for item in node.decorator_list])
            yield start, node.end_lineno, kind, node.name
        elif isinstance(node, (ast.If, ast.For, ast.AsyncFor, ast.While)):
            name = "if" if isinstance(node, ast.If) else "loop"
            yield node.lineno, node.body[-1].end_lineno, name, ""
            if node.orelse:
                yield node.orelse[0].lineno, node.orelse[-1].end_lineno, "else", ""
        elif isinstance(node, (ast.With, ast.AsyncWith, ast.Try, ast.ExceptHandler)):
            yield node.lineno, node.end_lineno, type(node).__name__.lower(), ""


def hierarchy(db, facts):
    """Group only evidence lines, without copying entire enclosing blocks."""
    documents = {}
    for i, fact in enumerate(facts):
        if fact["provenance"] not in ("static", "compiler"):
            continue
        path, line = fact["path"], fact["line"]
        document = documents.setdefault(path, {"path": path, "children": {}, "facts": []})
        parent = document
        for start, end, kind, name in db.execute(
            """SELECT start,end,kind,name FROM regions
               WHERE path=? AND start<=? AND end>=?
               ORDER BY start, end DESC, kind, name""",
            (path, line, line),
        ):
            key = (start, end, kind, name)
            parent = parent["children"].setdefault(
                key, {"kind": kind, "name": name, "start": start, "end": end, "children": {}, "facts": []}
            )
        parent["facts"].append(i)

    def simplify(node):
        children = node.pop("children")
        if children:
            node["children"] = [simplify(child) for child in children.values()]
        if not node["facts"]:
            del node["facts"]
        return node

    return [simplify(document) for document in documents.values()]
