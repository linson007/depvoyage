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


def local_versions(tree):
    """Map simple local writes and reads to reaching names shared by both extractors."""
    versions = {}

    def block(statements, state, writes):
        for stmt in statements:
            if isinstance(stmt, ast.If):
                read(stmt.test, state)
                yes = block(stmt.body, state.copy(), writes)
                no = block(stmt.orelse, state.copy(), writes)
                for name in yes.keys() | no.keys():
                    state[name] = yes.get(name, {name}) | no.get(name, {name})
                continue
            # Evaluate the entire RHS (including call arguments) before rebinding.
            read(stmt, state)
            target = writes.get(stmt)
            if target is not None:
                version = f"{target.id}@{target.lineno}.{target.col_offset}"
                versions[target] = (version,)
                state[target.id] = {version}
        return state

    def read(expr, state):
        for node in ast.walk(expr):
            if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load) and node.id in state:
                versions[node] = tuple(sorted(state[node.id]))

    for fn in ast.walk(tree):
        if not isinstance(fn, FUNCTION):
            continue
        seen = {arg.arg for arg in ast.walk(fn.args) if isinstance(arg, ast.arg)}
        repeated = set()
        writes = {}
        for stmt in ast.walk(fn):
            if stmt is fn:
                continue
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                target = stmt.targets[0]
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                target = stmt.target
            elif isinstance(stmt, (ast.NamedExpr, ast.Lambda, ast.comprehension)):
                break
            elif isinstance(stmt, ast.stmt) and not isinstance(
                stmt, (ast.If, ast.Expr, ast.Return, ast.Pass, ast.Raise, ast.Assert)
            ):
                break
            else:
                continue
            if not isinstance(target, ast.Name):
                break
            writes[stmt] = target
            if target.id in seen:
                repeated.add(target.id)
            seen.add(target.id)
        else:
            if repeated:
                block(fn.body, {}, {s: t for s, t in writes.items() if t.id in repeated})
    return versions


def bindings(path, source, tree, versions):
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
                    for value_name in versions.get(value, (ast.unparse(value),)):
                        yield f"{symbol}#{slot}", "py_argument", f"value:{caller}:{value_name}", node.lineno
            target = None
            if isinstance(parent, ast.Assign) and len(parent.targets) == 1:
                target = parent.targets[0]
            elif isinstance(parent, ast.AnnAssign) and parent.value is node:
                target = parent.target
            elif isinstance(parent, ast.Return):
                yield symbol, "py_result", caller, node.lineno
            if isinstance(target, ast.Name):
                result = versions.get(target, (target.id,))[0]
                yield symbol, "py_result", f"value:{caller}:{result}", node.lineno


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
