"""Join Python import calls to file-local declarations without importing source."""

import ast
import symtable
from pathlib import PurePosixPath

FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)


def imports(tree, package, unit):
    aliases = {}
    for stmt in tree.body:
        if not isinstance(stmt, (ast.Import, ast.ImportFrom)):
            continue
        prefix = []
        if isinstance(stmt, ast.ImportFrom):
            if stmt.level:
                if stmt.level - 1 > len(package):
                    continue
                prefix.extend(package[: len(package) - stmt.level + 1])
            if stmt.module:
                prefix.extend(stmt.module.split("."))
        for alias in stmt.names:
            if alias.name == "*":
                continue
            parts = [*prefix, *alias.name.split(".")]
            if isinstance(stmt, ast.Import) and not alias.asname:
                parts = parts[:1]
            name = alias.asname or parts[-1]
            if not getattr(stmt, "level", 0) and unit and parts[0] == unit:
                parts = parts[1:]
            aliases[name] = parts if name not in aliases else None
    return aliases


def imported_name(expr, aliases, globals_, local):
    attrs = []
    while isinstance(expr, ast.Attribute):
        attrs.append(expr.attr)
        expr = expr.value
    if not isinstance(expr, ast.Name) or aliases.get(expr.id) is None:
        return
    if globals_.lookup(expr.id).is_assigned():
        return
    if local is not None:
        try:
            item = local.lookup(expr.id)
        except KeyError:
            return
        if not item.is_global() or item.is_assigned():
            return
    return ".".join(aliases[expr.id] + attrs[::-1])


def bindings(path, source, tree):
    """A key contains the permission scope, dotted symbol and argument slot."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    unit = parts.pop(0) if len(parts) > 1 else ""
    package = parts[:-1]
    if parts[-1] == "__init__":
        parts.pop()
    for fn in tree.body:
        if not isinstance(fn, FUNCTION):
            continue
        symbol = unit + "/" + ".".join([*parts, fn.name])
        node = f"python:{path}.{fn.name}"
        yield symbol, "definition", node, fn.lineno
        for i, param in enumerate(fn.args.posonlyargs + fn.args.args):
            yield f"{symbol}#{i}", "definition", f"value:{node}:{param.arg}", param.lineno
        for param in fn.args.args + fn.args.kwonlyargs:
            yield f"{symbol}#{param.arg}", "definition", f"value:{node}:{param.arg}", param.lineno
    aliases = imports(tree, package, unit)
    if not aliases:
        return
    module = symtable.symtable(source, path, "exec")
    tables = {(t.get_name(), t.get_lineno()): t for t in module.get_children()}
    for stmt in tree.body:
        local = None
        caller = "python:" + path
        if isinstance(stmt, FUNCTION):
            local = tables.get((stmt.name, stmt.lineno))
            if local is None:
                continue
            caller += "." + stmt.name
            pending = [(n, None) for n in stmt.body]
        else:
            pending = [(stmt, None)]
        while pending:
            node, parent = pending.pop()
            if isinstance(
                node,
                (
                    *FUNCTION,
                    ast.ClassDef,
                    ast.Lambda,
                    ast.ListComp,
                    ast.SetComp,
                    ast.DictComp,
                    ast.GeneratorExp,
                ),
            ):
                continue
            pending.extend((n, node) for n in ast.iter_child_nodes(node))
            if not isinstance(node, ast.Call):
                continue
            name = imported_name(node.func, aliases, module, local)
            if not name:
                continue
            symbol = unit + "/" + name
            yield symbol, "py_calls", caller, node.lineno
            args = list(enumerate(node.args)) + [(kw.arg, kw.value) for kw in node.keywords if kw.arg]
            for slot, value in args:
                if isinstance(value, (ast.Name, ast.Attribute)):
                    yield (
                        f"{symbol}#{slot}",
                        "py_argument",
                        f"value:{caller}:{ast.unparse(value)}",
                        node.lineno,
                    )
            if (
                isinstance(parent, ast.Assign)
                and len(parent.targets) == 1
                and isinstance(parent.targets[0], ast.Name)
            ):
                yield symbol, "py_result", f"value:{caller}:{parent.targets[0].id}", node.lineno
            elif isinstance(parent, ast.Return):
                yield symbol, "py_result", caller, node.lineno


def neighbors(db, node):
    # Use two indexed scans rather than re-parsing transitive callers at refresh.
    for side in ("r", "d"):
        rows = db.execute(
            f"""SELECT r.node,r.role,d.node,r.path,r.line,f.digest,d.path,d.line,g.digest
                            FROM bindings r JOIN bindings d ON d.symbol=r.symbol
                            JOIN files f ON f.path=r.path JOIN files g ON g.path=d.path
                            WHERE d.role='definition' AND r.role!='definition' AND {side}.node=?
                            ORDER BY r.path,r.line,d.path,d.line LIMIT 101""",
            (node,),
        )
        for src, rel, dst, *location in rows:
            if rel == "py_result":
                src, dst = dst, src
            yield (src, rel, dst, *location)
