"""Join Python import calls to file-local declarations without importing source."""

import ast
from collections import Counter
from itertools import chain
from pathlib import PurePosixPath

FOR_LOOPS = (ast.For, ast.AsyncFor)
FUNCTION = (ast.FunctionDef, ast.AsyncFunctionDef)
EAGER_COMPS = (ast.ListComp, ast.SetComp, ast.DictComp)
COMPREHENSIONS = (*EAGER_COMPS, ast.GeneratorExp)
NESTED_SCOPES = (*FUNCTION, ast.ClassDef, ast.Lambda, *COMPREHENSIONS)


def imports(statements, package, unit):
    aliases = {}
    for stmt in statements:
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


def target_only_names(fn, nested_locals, target_aliases):
    """Inlined comprehension targets can look like function assignments on 3.12+."""
    candidates = target_aliases.copy()
    if not candidates:
        return candidates
    targets = set()
    pending = list(fn.body)
    while pending:
        node = pending.pop()
        if isinstance(node, (*FUNCTION, ast.ClassDef, ast.Lambda)):
            # Defaults, decorators and class bases can bind names in fn.
            for field, value in ast.iter_fields(node):
                if field == "body":
                    continue
                if isinstance(value, ast.AST):
                    pending.append(value)
                elif isinstance(value, list):
                    pending.extend(value)
            continue
        pending.extend(ast.iter_child_nodes(node))
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            if node in nested_locals:
                targets.add(node.id)
            else:
                candidates.discard(node.id)
        elif isinstance(node, ast.ExceptHandler):
            candidates.discard(node.name)
        elif hasattr(ast, "pattern") and isinstance(node, ast.pattern):
            candidates.discard(getattr(node, "name", None))
            candidates.discard(getattr(node, "rest", None))
    return candidates & targets


def imported_name(expr, aliases, globals_, local, nested_locals, target_only):
    attrs = []
    while isinstance(expr, ast.Attribute):
        attrs.append(expr.attr)
        expr = expr.value
    if expr in nested_locals or not isinstance(expr, ast.Name) or aliases.get(expr.id) is None:
        return
    if globals_.lookup(expr.id).is_assigned():
        return
    if local is not None:
        try:
            item = local.lookup(expr.id)
        except KeyError:
            # Before comprehension inlining, implicit globals can appear only
            # in the child table. An enclosing local would appear here too.
            item = None
        if (
            item is not None
            and (not item.is_global() or item.is_assigned())
            and (
                expr.id not in target_only or item.is_parameter() or item.is_imported() or item.is_namespace()
            )
        ):
            return
    return ".".join(aliases[expr.id] + attrs[::-1])


def loop_targets(target):
    """Return names in assignment order, or None for an unsupported pattern."""
    if isinstance(target, ast.Name):
        return [target]
    if not isinstance(target, (ast.Tuple, ast.List)):
        return None
    names = []
    for part in target.elts:
        if isinstance(part, ast.Starred):
            if not isinstance(part.value, ast.Name):
                return None
            names.append(part.value)
        else:
            nested = loop_targets(part)
            if nested is None:
                return None
            names.extend(nested)
    return names


def match_row(pattern, value, sources):
    """Collect expressions by write site. Discard all matches on any mismatch."""
    if isinstance(pattern, ast.Name):
        sources[pattern].append(value)
        return True
    if not isinstance(value, (ast.Tuple, ast.List)):
        return False
    items = value.elts
    if any(isinstance(item, ast.Starred) for item in items):
        return False
    parts = pattern.elts
    stars = sum(isinstance(part, ast.Starred) for part in parts)
    if stars > 1 or len(items) < len(parts) - stars:
        return False
    if not stars and len(items) != len(parts):
        return False
    index = 0
    for part in parts:
        if isinstance(part, ast.Starred):
            end = index + len(items) - len(parts) + 1
            sources[part.value].extend(items[index:end])
            index = end
        else:
            if not match_row(part, items[index], sources):
                return False
            index += 1
    return True


def loop_sources(loop, literal=None):
    """Map each target occurrence to its inputs, preserving header AST identities."""
    targets = loop_targets(loop.target)
    if targets is None:
        return None
    iterable = literal or loop.iter
    if (
        isinstance(loop, ast.For)
        and isinstance(loop.target, (ast.Tuple, ast.List))
        and isinstance(iterable, (ast.Tuple, ast.List))
    ):
        sources = {target: [] for target in targets}
        if all(match_row(loop.target, row, sources) for row in iterable.elts):
            return sources
    return {target: [loop.iter] for target in targets}


def successors(statements, following, edges, loop_test=None, loop_exit=None):
    """Wire a supported block backwards, returning its entry statement."""
    for stmt in reversed(statements):
        if isinstance(stmt, ast.If):
            edges[stmt] = (
                successors(stmt.body, following, edges, loop_test, loop_exit),
                successors(stmt.orelse, following, edges, loop_test, loop_exit),
            )
        elif isinstance(stmt, (ast.While, *FOR_LOOPS)):
            # A for header evaluates the iterable once. Back edges go
            # straight to the next-item check, which reads no locals.
            check = ast.Pass() if isinstance(stmt, FOR_LOOPS) else stmt
            # Only the body binds new loop targets. Exits inside else
            # still belong to the enclosing loop.
            body = successors(stmt.body, check, edges, check, following)
            exhausted = successors(stmt.orelse, following, edges, loop_test, loop_exit)
            if isinstance(stmt, FOR_LOOPS):
                edges[stmt] = (check,)
                for target in reversed(loop_targets(stmt.target)):
                    edges[target] = (body,)
                    body = target
            edges[check] = (body, exhausted)
        elif isinstance(stmt, ast.Continue):
            edges[stmt] = (loop_test,)
        elif isinstance(stmt, ast.Break):
            edges[stmt] = (loop_exit,)
        elif isinstance(stmt, (ast.Return, ast.Raise)):
            edges[stmt] = ()
        else:
            edges[stmt] = (following,)
        following = stmt
    return following


def live_blocks(body, unreachable):
    """Group straight-line statements and link each block to its predecessors."""
    edges = {}
    entry = successors(body, None, edges)
    leaders = {entry}
    # Split at branch destinations and joins.
    seen = set()
    for targets in edges.values():
        for dest in targets:
            if len(targets) > 1 or dest in seen:
                leaders.add(dest)
            seen.add(dest)

    blocks = {}
    parents = {entry: [None]}  # Original inputs, even if entry is a loop test.
    pending = [entry]
    while pending:
        start = pending.pop()
        block = blocks[start] = [start]
        targets = edges[start]
        while len(targets) == 1 and targets[0] is not None and targets[0] not in leaders:
            block.append(targets[0])
            targets = edges[targets[0]]
        for dest in targets:
            if dest is None:
                continue
            if dest not in parents:
                parents[dest] = []
                pending.append(dest)
            parents[dest].append(start)
    if unreachable is not None:
        live = {stmt for block in blocks.values() for stmt in block}
        unreachable.update(edges.keys() - live)
    return blocks, parents


def incoming_versions(start, name, parents, last):
    """Stop each backward path at its nearest write or the function entry."""
    pending = parents[start].copy()
    seen = set()
    values = set()
    while pending:
        block = pending.pop()
        if block in seen:
            continue
        seen.add(block)
        if block is None:
            values.add(name)
        elif name in last[block]:
            values.add(last[block][name])
        else:
            pending.extend(parents[block])
    return tuple(sorted(values))


def statement_expr(stmt):
    if isinstance(stmt, (ast.If, ast.While)):
        return stmt.test
    if isinstance(stmt, FOR_LOOPS):
        return stmt.iter
    return stmt


def builtin_read_scopes(functions, module, nested_locals):
    """Collect unshadowed implicit globals in one walk of the scope tree."""
    if module is None:
        return {}
    candidates = {"bool", "len"}
    for name in candidates.intersection(module.get_identifiers()):
        symbol = module.lookup(name)
        if symbol.is_local() or symbol.is_declared_global():
            candidates.remove(name)
    scopes = {}
    pending = [(module, candidates)]
    while pending:
        table, available = pending.pop()
        key = table.get_name(), table.get_lineno()
        # A default comprehension can share the def's name and line.
        # Its implicit iterator parameter cannot occur in a source signature.
        if table.get_type() == "function" and key in functions and ".0" not in table.get_identifiers():
            allowed = available.copy()
            local = set()
            for name in available.intersection(table.get_identifiers()):
                symbol = table.lookup(name)
                if symbol.is_declared_global() or not symbol.is_global():
                    allowed.remove(name)
                    if symbol.is_local() and not (
                        symbol.is_parameter() or symbol.is_imported() or symbol.is_namespace()
                    ):
                        local.add(name)
            # Inlined targets can mask a sibling's implicit global. Before
            # inlining, a comprehension-only global can be absent from this table.
            allowed.update(target_only_names(functions[key], nested_locals, local))
            scopes[key] = available = allowed
        pending.extend((child, available) for child in table.get_children())
    return scopes


def supported_clause(clause, scope):
    return (not clause.is_async or isinstance(scope, ast.AsyncFunctionDef)) and (
        loop_targets(clause.target) is not None
    )


def comprehension_locals(node):
    """All clauses share a scope except the outermost iterable expression."""
    names = set()
    for clause in node.generators:
        for target in ast.walk(clause.target):
            if isinstance(target, ast.Name) and isinstance(target.ctx, ast.Store):
                names.add(target.id)
    first = node.generators[0].iter
    pending = list(ast.iter_child_nodes(node))
    while pending:
        child = pending.pop()
        if child is first:
            continue
        if isinstance(child, ast.Name) and child.id in names:
            yield child
        pending.extend(ast.iter_child_nodes(child))


def lambda_reads(node):
    """Defaults run outside the lambda. Parameters bind only in its body."""
    params = {arg.arg for arg in ast.iter_child_nodes(node.args) if isinstance(arg, ast.arg)}
    for child in ast.walk(node.body):
        if isinstance(child, ast.Name) and isinstance(child.ctx, ast.Load):
            yield child, child.id in params


def mark_safe_tests(node, tests, read_builtins=(), nested_locals=()):
    """Mark truth tests, direct None checks and builtin reads before visiting children."""
    if isinstance(node, (ast.If, ast.While, ast.IfExp, ast.Assert)):
        tests.add(node.test)
    elif isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
        tests.add(node.operand)
    elif isinstance(node, ast.BoolOp) and node in tests:
        tests.update(node.values)
    elif (
        isinstance(node, ast.Compare) and len(node.ops) == 1 and isinstance(node.ops[0], (ast.Is, ast.IsNot))
    ):
        left, right = node.left, node.comparators[0]
        for operand, other in ((left, right), (right, left)):
            if isinstance(operand, ast.Name) and isinstance(other, ast.Constant) and other.value is None:
                tests.add(operand)
    elif (
        isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in read_builtins
        and node.func not in nested_locals
        and len(node.args) == 1
        and not node.keywords
        and isinstance(node.args[0], ast.Name)
    ):
        tests.add(node.args[0])


def reaching_literal(
    loop, start, offset, blocks, parents, writes, read_builtins, nested_locals=(), safe_targets=()
):
    """Require the same fresh literal on every path, even for single-write locals."""
    name = loop.iter.id

    def unsafe_read(stmt, header_only=False):
        # Mark individual occurrences, never the whole expression. A BoolOp
        # can return an operand unless its result is itself only truth-tested.
        expr = statement_expr(stmt) if header_only else stmt
        tests = {expr} if header_only and isinstance(stmt, (ast.If, ast.While)) else set()
        pending = [expr]
        while pending:
            node = pending.pop()
            if isinstance(node, NESTED_SCOPES):
                # The enclosing function's builtin lookup cannot certify nested calls.
                if any(
                    isinstance(n, ast.Name) and n.id == name and isinstance(n.ctx, ast.Load)
                    for n in ast.walk(node)
                    if n not in nested_locals
                ):
                    return True
                continue
            pending.extend(ast.iter_child_nodes(node))
            mark_safe_tests(node, tests, read_builtins)
            if (
                isinstance(node, ast.Name)
                and node.id == name
                and isinstance(node.ctx, ast.Load)
                and node not in tests
            ):
                return True
        return False

    # An active iterator can observe modifications made between iterations.
    if any(unsafe_read(stmt) for stmt in loop.body):
        return None
    pending = [(start, offset)]
    seen = set()
    literal = None
    prior_patterns = set()
    while pending:
        block, end = pending.pop()
        if (block, end) in seen:
            continue
        seen.add((block, end))
        for index in reversed(range(end)):
            stmt = blocks[block][index]
            if stmt in writes and writes[stmt].id == name:
                if not isinstance(stmt, (ast.Assign, ast.AnnAssign)):
                    return None
                if not isinstance(stmt.value, (ast.Tuple, ast.List)):
                    return None
                if literal is not None and literal is not stmt.value:
                    return None
                literal = stmt.value
                break
            # Only defer the bare header read. The predecessor walk still
            # checks target writes, body paths and the loop's else block.
            if (
                isinstance(stmt, ast.For)
                and isinstance(stmt.iter, ast.Name)
                and stmt.iter.id == name
                and isinstance(stmt.target, (ast.Tuple, ast.List))
            ):
                prior_patterns.add(stmt.target)
                continue
            # Even a simple alias could expose a mutable row.
            if unsafe_read(stmt, header_only=True):
                return None
        else:
            for parent in parents[block]:
                if parent is None:
                    return None
                pending.append((parent, len(blocks[parent])))
    if literal is None:
        return None
    for pattern in prior_patterns:
        # A target holding a nested sequence could mutate it through an
        # alias without another read of the collection name.
        sources = {target: [] for target in loop_targets(pattern)}
        if not all(match_row(pattern, row, sources) for row in literal.elts):
            return None
        if any(
            isinstance(item, (ast.List, ast.Tuple))
            for target, items in sources.items()
            if target not in safe_targets
            for item in items
        ):
            return None
    return literal


def local_versions(tree, unreachable=None, literals=None, module=None, nested_locals=None):
    """Map simple writes and reads to reaching names and flag dead statements."""
    versions = {}
    if nested_locals is None:
        nested_locals = set()
    # Lexical bindings still apply when unsupported statements stop versioning.
    deferred_reads = {}
    functions = {}
    for node in ast.walk(tree):
        if isinstance(node, FUNCTION):
            functions[node.name, node.lineno] = node
        elif isinstance(node, ast.alias) and node.name == "*":
            module = None
        elif isinstance(node, COMPREHENSIONS):
            nested_locals.update(comprehension_locals(node))
        elif isinstance(node, ast.Lambda):
            reads = deferred_reads[node] = set()
            for read, local in lambda_reads(node):
                reads.add(read)
                if local:
                    nested_locals.add(read)
    read_scopes = builtin_read_scopes(functions, module, nested_locals) if literals is not None else {}
    for key, fn in functions.items():
        read_builtins = read_scopes.get(key, ())
        seen = {arg.arg for arg in ast.iter_child_nodes(fn.args) if isinstance(arg, ast.arg)}
        repeated = set()
        writes = {}
        deferred = set()
        # Defaults and decorators create lambdas in the enclosing scope.
        for stmt in chain.from_iterable(map(ast.walk, fn.body)):
            if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1:
                targets = stmt.targets
            elif isinstance(stmt, FOR_LOOPS):
                if isinstance(stmt, ast.AsyncFor) and not isinstance(fn, ast.AsyncFunctionDef):
                    break
                targets = loop_targets(stmt.target)
            elif isinstance(stmt, ast.AnnAssign) and stmt.value is not None:
                targets = [stmt.target]
            elif isinstance(stmt, ast.Lambda):
                # Keep deferred comprehensions outside eager flow analysis.
                if any(isinstance(n, EAGER_COMPS) for n in ast.walk(stmt)):
                    break
                deferred.update(deferred_reads[stmt])
                continue
            elif isinstance(stmt, ast.comprehension):
                # Suspension preserves the enclosing frame's local bindings.
                if not supported_clause(stmt, fn):
                    break
                continue
            elif (
                isinstance(stmt, (ast.NamedExpr, ast.GeneratorExp))
                or isinstance(stmt, ast.stmt)
                and not isinstance(
                    stmt,
                    (
                        ast.If,
                        ast.While,
                        ast.Break,
                        ast.Continue,
                        ast.Expr,
                        ast.Return,
                        ast.Pass,
                        ast.Raise,
                        ast.Assert,
                    ),
                )
            ):
                break
            else:
                continue
            if targets is None or not all(isinstance(t, ast.Name) for t in targets):
                break
            for target in targets:
                writes[target if isinstance(stmt, FOR_LOOPS) else stmt] = target
                if target.id in seen:
                    repeated.add(target.id)
                seen.add(target.id)
        else:
            sites = {
                stmt: (t.id, f"{t.id}@{t.lineno}.{t.col_offset}")
                for stmt, t in writes.items()
                if t.id in repeated
            }
            # A closure can observe later writes even if created before the
            # literal assignment. Never resolve its reads at creation time.
            free_reads = deferred - nested_locals
            captured = {n.id for n in free_reads}
            blocks, parents = live_blocks(fn.body, unreachable)
            if captured & repeated:
                # Invocation order is unknown. Include every live write to
                # captured names as well as their entry values.
                possible = {name: [name] for name in captured & repeated}
                for block in blocks.values():
                    for stmt in block:
                        if stmt in sites:
                            name, version = sites[stmt]
                            if name in possible:
                                possible[name].append(version)
                for read in free_reads:
                    if read.id in possible:
                        versions[read] = tuple(possible[read.id])
            # Only writes within a block need storage. A back edge can see
            # the block's final write even before its first assignment.
            last = {
                start: dict(sites[stmt] for stmt in block if stmt in sites) for start, block in blocks.items()
            }
            named_loops = []
            unsafe_versions = set()
            dynamic_locals = False
            for start, block in blocks.items():
                current = {}
                for offset, stmt in enumerate(block):
                    expr = statement_expr(stmt)
                    if (
                        literals is not None
                        and isinstance(stmt, ast.For)
                        and isinstance(stmt.target, (ast.Tuple, ast.List))
                        and isinstance(expr, ast.Name)
                    ):
                        named_loops.append((stmt, start, offset))
                    tests = set()
                    if expr is not stmt:
                        mark_safe_tests(stmt, tests)
                    # Visit parents first so only truth-tested Boolean results
                    # propagate safety. Keep all reads for ordinary guard flow.
                    pending = [(expr, read_builtins)]
                    while pending:
                        node, scope_builtins = pending.pop()
                        # Eager comprehensions inherit eligible builtins. nested_locals
                        # tracks target shadowing, leaving each first iterable in its
                        # enclosing scope.
                        if isinstance(node, NESTED_SCOPES) and not isinstance(node, EAGER_COMPS):
                            scope_builtins = ()
                        pending.extend((child, scope_builtins) for child in ast.iter_child_nodes(node))
                        if literals is not None:
                            mark_safe_tests(node, tests, scope_builtins, nested_locals)
                        if not isinstance(node, ast.Name) or not isinstance(node.ctx, ast.Load):
                            continue
                        if node in nested_locals or node in deferred:
                            continue
                        if node.id in repeated:
                            if node.id not in current:
                                current[node.id] = incoming_versions(start, node.id, parents, last)
                            if current[node.id] != (node.id,):
                                versions[node] = current[node.id]
                        if literals is not None:
                            if node.id in {"locals", "vars", "eval", "exec"}:
                                dynamic_locals = True
                            if node not in tests:
                                unsafe_versions.update(versions.get(node, (node.id,)))
                    if stmt in sites:
                        name, version = sites[stmt]
                        versions[writes[stmt]] = current[name] = (version,)
            if named_loops:
                # Wait for reads in every live block, including back edges.
                # A deferred free read can observe any version of its name.
                safe_targets = set()
                # Dynamic access to the local namespace can bypass Name loads.
                if not dynamic_locals:
                    for target in writes:
                        if not isinstance(target, ast.Name) or target.id in captured:
                            continue
                        version = sites[target][1] if target in sites else target.id
                        if version not in unsafe_versions:
                            safe_targets.add(target)
                for loop, start, offset in named_loops:
                    literals[loop] = (
                        None
                        if loop.iter.id in captured
                        else reaching_literal(
                            loop,
                            start,
                            offset,
                            blocks,
                            parents,
                            writes,
                            read_builtins,
                            nested_locals,
                            safe_targets,
                        )
                    )
    return versions


def resolved_loops(tree, literals):
    return {
        node: loop_sources(node, literals.get(node)) for node in ast.walk(tree) if isinstance(node, FOR_LOOPS)
    }


def class_bindings(path, tree, unit, parts):
    """Avoid confusing an imported module function with an instance method."""

    def bindings_in(body):
        names = Counter()
        pending = list(body)
        while pending:
            item = pending.pop()
            if isinstance(item, (*FUNCTION, ast.ClassDef)):
                names[item.name] += 1
            elif isinstance(item, ast.Name) and isinstance(item.ctx, (ast.Store, ast.Del)):
                names[item.id] += 1
            elif isinstance(item, ast.alias):
                names[item.asname or item.name.split(".")[0]] += 1
            elif not isinstance(item, NESTED_SCOPES):
                pending.extend(ast.iter_child_nodes(item))
        return names

    if not any(isinstance(item, ast.ClassDef) for item in tree.body):
        return
    counts = bindings_in(tree.body)
    for cls in tree.body:
        if not isinstance(cls, ast.ClassDef) or counts[cls.name] != 1 or cls.decorator_list:
            continue
        methods = [item for item in cls.body if isinstance(item, FUNCTION)]
        unique = bindings_in(cls.body)
        modes = ["instance"]
        for method in methods:
            if unique[method.name] != 1 or method.decorator_list:
                continue
            if method.name not in ("__enter__", "__aenter__"):
                continue
            args = method.args.posonlyargs + method.args.args
            if not args or not isinstance(method.body[-1], ast.Return):
                continue
            receiver = args[0].arg
            if any(
                isinstance(n, ast.Name) and n.id == receiver and not isinstance(n.ctx, ast.Load)
                for n in ast.walk(method)
            ):
                continue
            if all(
                isinstance(n.value, ast.Name) and n.value.id == receiver
                for n in ast.walk(method)
                if isinstance(n, ast.Return)
            ):
                if method.name == "__enter__" and isinstance(method, ast.FunctionDef):
                    modes.append("with")
                if method.name == "__aenter__" and isinstance(method, ast.AsyncFunctionDef):
                    modes.append("async_with")
        for method in methods:
            if unique[method.name] != 1 or method.decorator_list:
                continue
            key = ".".join([*parts, cls.name, method.name])
            for mode in modes:
                yield (
                    f"{unit}/@{mode}:{key}",
                    "definition",
                    f"python:{path}.{cls.name}.{method.name}",
                    method.lineno,
                )


def constructor_fields(cls, resolve):
    """Accept only unconditional constructor assignments without other writes."""
    writes = Counter(
        n.attr
        for n in ast.walk(cls)
        if isinstance(n, ast.Attribute)
        and isinstance(n.value, ast.Name)
        and n.value.id == "self"
        and isinstance(n.ctx, (ast.Store, ast.Del))
    )
    fields = {}
    for fn in cls.body:
        if not isinstance(fn, FUNCTION) or fn.name != "__init__" or fn.decorator_list:
            continue
        params = {a.arg: a.annotation for a in fn.args.args + fn.args.kwonlyargs if a.annotation}
        for n in ast.walk(fn):
            if isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
                params.pop(n.id, None)
        for stmt in fn.body:
            if not isinstance(stmt, ast.Assign) or len(stmt.targets) != 1:
                continue
            target = stmt.targets[0]
            if not (
                isinstance(target, ast.Attribute)
                and isinstance(target.value, ast.Name)
                and target.value.id == "self"
                and writes[target.attr] == 1
            ):
                continue
            value = stmt.value
            expr = value.func if isinstance(value, ast.Call) else params.get(getattr(value, "id", None))
            if expr and (name := resolve(expr)):
                fields[target.attr] = name
    return fields


def receiver_calls(fn, resolve, nested_locals, fields):
    """Only single-bound local receivers with a lexical source of type evidence."""
    writes = Counter()
    for node in ast.walk(fn):
        if isinstance(node, ast.Name) and isinstance(node.ctx, (ast.Store, ast.Del)):
            writes[node.id] += 1
        elif isinstance(node, ast.arg):
            writes[node.arg] += 1
        elif isinstance(node, (ast.ExceptHandler, *FUNCTION, ast.ClassDef)):
            writes[node.name] += 1
        elif isinstance(node, ast.alias):
            writes[node.asname or node.name.split(".")[0]] += 1
        elif hasattr(ast, "pattern") and isinstance(node, ast.pattern):
            writes[getattr(node, "name", None)] += 1
            writes[getattr(node, "rest", None)] += 1
        elif isinstance(node, (ast.Global, ast.Nonlocal)):
            for name in node.names:
                writes[name] += 1

    types = {}
    for arg in fn.args.posonlyargs + fn.args.args + fn.args.kwonlyargs:
        if arg.annotation and writes[arg.arg] == 1:
            name = resolve(arg.annotation)
            if name:
                types[arg.arg] = ("instance", name)

    def bind(env, target, expr, mode):
        if isinstance(target, ast.Name) and writes[target.id] == 1 and isinstance(expr, ast.Call):
            name = resolve(expr.func)
            if name:
                env[target.id] = (mode, name)

    sites = {}

    def visit(body, env):
        for item in body:
            if isinstance(item, (ast.With, ast.AsyncWith)):
                inner = env.copy()
                for ctx in item.items:
                    bind(
                        inner,
                        ctx.optional_vars,
                        ctx.context_expr,
                        "with" if isinstance(item, ast.With) else "async_with",
                    )
                visit(item.body, inner)
                continue
            # The main binding walk excludes unreachable and nested scopes.
            for call in ast.walk(item):
                if not isinstance(call, ast.Call) or not isinstance(call.func, ast.Attribute):
                    continue
                obj = call.func.value
                if isinstance(obj, ast.Name) and obj not in nested_locals and obj.id in env:
                    mode, name = env[obj.id]
                    sites[call] = mode, name + "." + call.func.attr
                elif (
                    isinstance(obj, ast.Attribute)
                    and isinstance(obj.value, ast.Name)
                    and obj.value.id == "self"
                    and writes["self"] == 1
                    and obj.attr in fields
                    and obj.value not in nested_locals
                    and not fn.decorator_list
                ):
                    sites[call] = "instance", fields[obj.attr] + "." + call.func.attr
                elif isinstance(obj, ast.Call):
                    name = resolve(obj.func)
                    if name:
                        sites[call] = "instance", name + "." + call.func.attr
            if isinstance(item, ast.Assign) and len(item.targets) == 1:
                bind(env, item.targets[0], item.value, "instance")
            elif isinstance(item, ast.AnnAssign):
                bind(env, item.target, item.value, "instance")

    visit(fn.body, types)
    return sites


def bindings(path, tree, versions, unreachable=(), loops=None, *, module, nested_locals=None):
    """A key contains the permission scope, dotted symbol and argument slot."""
    parts = list(PurePosixPath(path).with_suffix("").parts)
    unit = parts.pop(0) if len(parts) > 1 else ""
    if len(parts) > 1 and parts[0] == "src":
        parts.pop(0)
    package = parts[:-1]
    if parts[-1] == "__init__":
        parts.pop()
        for name, target in imports(tree.body, package, unit).items():
            if target:
                yield unit + "/" + ".".join(target), "reexport", unit + "/" + ".".join([*parts, name]), 1
    yield from class_bindings(path, tree, unit, parts)
    for fn in tree.body:
        if not isinstance(fn, (*FUNCTION, ast.ClassDef)):
            continue
        export = unit + "/@export:" + ".".join([*parts, fn.name])
        yield export, "definition", f"python:{path}.{fn.name}", fn.lineno
        symbol = unit + "/" + ".".join([*parts, fn.name])
        node = f"python:{path}.{fn.name}"
        if isinstance(fn, ast.ClassDef):
            yield symbol, "class_definition", node, fn.lineno
            continue
        yield symbol, "definition", node, fn.lineno
        for i, param in enumerate(fn.args.posonlyargs + fn.args.args):
            yield f"{symbol}#{i}", "definition", f"value:{node}:{param.arg}", param.lineno
        for param in fn.args.args + fn.args.kwonlyargs:
            yield f"{symbol}#{param.arg}", "definition", f"value:{node}:{param.arg}", param.lineno
    # Keep declarations when scope analysis failed, but skip import resolution.
    if module is None:
        return
    for stmt in ast.walk(tree):
        if isinstance(stmt, ast.ImportFrom):
            # An explicit import is evidence of a reference, even inside TYPE_CHECKING.
            for parts_ in imports([stmt], package, unit).values():
                if parts_:
                    yield (
                        unit + "/@export:" + ".".join(parts_),
                        "imports_symbol",
                        "python:" + path,
                        stmt.lineno,
                    )
    absolute_roots = {
        root.split(".")[0]
        for stmt in tree.body
        for root in (
            [stmt.module]
            if isinstance(stmt, ast.ImportFrom) and not stmt.level and stmt.module
            else [a.name for a in stmt.names]
            if isinstance(stmt, ast.Import)
            else []
        )
    }
    aliases = imports(tree.body, package, unit)
    if not aliases:
        return
    tables = {(t.get_name(), t.get_lineno()): t for t in module.get_children()}
    # Register results before visiting calls, regardless of statement order.
    if loops is None or nested_locals is None:
        literals = {}
        nested_locals = set()
        local_versions(tree, literals=literals, module=module, nested_locals=nested_locals)
        if loops is None:
            loops = resolved_loops(tree, literals)
    target_aliases = {n.id for n in nested_locals if isinstance(n.ctx, ast.Store)} & aliases.keys()
    loop_results = {}
    awaited_results = {}
    for loop, sources in loops.items():
        if loop in unreachable:
            continue
        for target, inputs in (sources or {}).items():
            for expr in inputs:
                if isinstance(expr, ast.Call):
                    loop_results.setdefault(expr, []).append(target)
                elif isinstance(expr, ast.Await) and isinstance(expr.value, ast.Call):
                    # The matched input can be a row element or the entire iterable.
                    awaited_results.setdefault(expr.value, []).append(target)

    def scopes():
        for item in tree.body:
            if not isinstance(item, ast.ClassDef):
                yield item, "", tables, {}
                continue
            cls = tables.get((item.name, item.lineno))
            if cls is None:
                continue
            methods = {(t.get_name(), t.get_lineno()): t for t in cls.get_children()}
            fields = constructor_fields(
                item, lambda expr: imported_name(expr, aliases, module, None, nested_locals, set())
            )
            for method in item.body:
                if isinstance(method, FUNCTION):
                    yield method, "." + item.name, methods, fields

    for stmt, owner, scope_tables, fields in scopes():
        local = None
        target_only = set()
        receivers = {}
        caller = "python:" + path + owner
        if isinstance(stmt, FUNCTION):
            local = scope_tables.get((stmt.name, stmt.lineno))
            if local is None:
                continue
            target_only = target_only_names(stmt, nested_locals, target_aliases)
            receivers = receiver_calls(
                stmt,
                lambda expr, scope=local, targets=target_only: imported_name(
                    expr, aliases, module, scope, nested_locals, targets
                ),
                nested_locals,
                fields,
            )
            caller += "." + stmt.name
            pending = [(n, None) for n in stmt.body]
        else:
            pending = [(stmt, None)]
        while pending:
            node, destination = pending.pop()
            if node in unreachable:
                continue
            if isinstance(node, EAGER_COMPS):
                clauses = node.generators
                pending.append((clauses[0].iter, None))
                if any(not supported_clause(c, stmt) for c in clauses):
                    continue
                pending.extend((c.iter, None) for c in clauses[1:])
                pending.extend((test, None) for c in clauses for test in c.ifs)
                # Only direct element, key and value calls supply the collection.
                results = (node.key, node.value) if isinstance(node, ast.DictComp) else (node.elt,)
                for result in results:
                    if isinstance(result, ast.Await) and isinstance(stmt, ast.AsyncFunctionDef):
                        result = result.value
                    pending.append((result, destination if isinstance(result, ast.Call) else None))
                continue
            if isinstance(node, NESTED_SCOPES):
                continue
            for child in ast.iter_child_nodes(node):
                supplies_value = (
                    isinstance(node, (ast.Assign, ast.AnnAssign, ast.Return)) and child is node.value
                )
                pending.append((child, node if supplies_value else None))
            if not isinstance(node, ast.Call):
                continue
            if (
                isinstance(node.func, ast.Name)
                and node.func.id in ("isinstance", "issubclass")
                and len(node.args) == 2
                and node.func not in nested_locals
            ):
                name = node.func.id
                scope = local or module
                try:
                    builtin = scope.lookup(name).is_global()
                    global_name = module.lookup(name)
                    builtin = builtin and not (global_name.is_assigned() or global_name.is_imported())
                except KeyError:
                    # Builtins used only in a function may have no module symbol.
                    builtin = (
                        local is not None
                        and name in local.get_identifiers()
                        and local.lookup(name).is_global()
                    )
                if builtin:
                    check = imported_name(node.args[1], aliases, module, local, nested_locals, target_only)
                    if check:
                        yield unit + "/" + check, "type_check", caller, node.lineno
            if node in receivers:
                mode, target = receivers[node]
                yield unit + "/@" + mode + ":" + target, "py_receiver", caller, node.lineno
                continue
            name = imported_name(node.func, aliases, module, local, nested_locals, target_only)
            if not name:
                continue
            symbol = unit + "/" + name
            yield symbol, "py_calls", caller, node.lineno
            # Absolute, checkout-qualified imports may name a sibling repository.
            repo, sep, qualified = name.partition(".")
            if sep and "." in qualified and repo != unit and repo in absolute_roots:
                yield repo + "/" + qualified, "py_calls", caller, node.lineno
                yield "@package:" + name, "py_calls", caller, node.lineno
            args = list(enumerate(node.args)) + [(kw.arg, kw.value) for kw in node.keywords if kw.arg]
            for slot, value in args:
                if isinstance(value, (ast.Name, ast.Attribute)):
                    if any(part in nested_locals for part in ast.walk(value)):
                        continue
                    for value_name in versions.get(value, (ast.unparse(value),)):
                        yield f"{symbol}#{slot}", "py_argument", f"value:{caller}:{value_name}", node.lineno
            targets = loop_results.get(node, ())
            if isinstance(stmt, ast.AsyncFunctionDef):
                targets = awaited_results.get(node, targets)
            if isinstance(destination, ast.Assign) and len(destination.targets) == 1:
                targets = destination.targets
            elif isinstance(destination, ast.AnnAssign):
                targets = [destination.target]
            elif isinstance(destination, ast.Return):
                yield symbol, "py_result", caller, node.lineno
            for target in targets:
                if not isinstance(target, ast.Name):
                    continue
                result = versions.get(target, (target.id,))[0]
                yield symbol, "py_result", f"value:{caller}:{result}", node.lineno


def resolve_exports(db):
    """Refresh one-hop package exports without copying caller facts across folder grants."""
    db.execute("DELETE FROM bindings WHERE role IN ('alias_definition','package_definition','alias_class')")
    db.execute("""INSERT INTO bindings
        SELECT DISTINCT d.path,e.node,'alias_definition',d.node,d.line FROM bindings e
        JOIN bindings d ON d.symbol=e.symbol AND d.role='definition'
        WHERE e.role='reexport' AND e.node!=e.symbol
        AND NOT EXISTS (SELECT 1 FROM bindings b WHERE b.symbol=e.node AND b.role='definition')""")

    # Fallback only for unambiguous absolute imports. Recompute on deletion
    # and addition so a new checkout can invalidate an earlier resolution.
    db.execute("""INSERT INTO bindings
        WITH candidates AS (
            SELECT DISTINCT '@package:' || substr(symbol,instr(symbol,'/')+1) AS key,
                   path,node,line FROM bindings
            WHERE role IN ('definition','alias_definition') AND instr(symbol,'/')>0
        )
        SELECT min(path),key,'package_definition',min(node),min(line) FROM candidates c
        WHERE EXISTS (SELECT 1 FROM bindings r WHERE r.symbol=c.key AND r.role='py_calls')
        AND NOT EXISTS (SELECT 1 FROM bindings x WHERE x.role IN ('definition','alias_definition')
            AND x.symbol=substr(c.key,10,instr(substr(c.key,10),'.')-1)
                || '/' || substr(c.key,10+instr(substr(c.key,10),'.')))
        GROUP BY key HAVING count(*)=1""")

    # A checkout can import src.pricing explicitly as well as placing src on
    # sys.path. Keep the extra spelling local, outside the package fallback.
    db.execute("""INSERT INTO bindings
        WITH refs AS (
            SELECT DISTINCT substr(symbol,1,instr(symbol,'/')) AS prefix,
                   substr(symbol,instr(symbol,'/')+1) AS name
            FROM bindings
            WHERE role IN ('py_calls','imports_symbol','py_argument','py_result','py_receiver','type_check')
              AND (symbol GLOB '*/src.*' OR symbol GLOB '*/@*:src.*')
              AND substr(symbol,1,instr(symbol,'/')) = substr(path,1,instr(path,'/'))
        )
        SELECT DISTINCT d.path,r.prefix || r.name,
               CASE d.role WHEN 'class_definition' THEN 'alias_class' ELSE 'alias_definition' END,
               d.node,d.line
        FROM refs r JOIN bindings d
          ON d.symbol = r.prefix || CASE WHEN r.name LIKE 'src.%' THEN substr(r.name,5)
              ELSE substr(r.name,1,instr(r.name,':')) || substr(r.name,instr(r.name,':')+5) END
        WHERE d.role IN ('definition','class_definition')
          AND substr(d.path,1,length(r.prefix)+4)=r.prefix || 'src/'""")


def neighbors(db, node):
    # Use two indexed scans rather than re-parsing transitive callers at refresh.
    for side in ("r", "d"):
        rows = db.execute(
            f"""SELECT r.node,r.role,d.node,r.path,r.line,f.digest,d.path,d.line,g.digest
                            FROM bindings r JOIN bindings d ON d.symbol=r.symbol
                            JOIN files f ON f.path=r.path JOIN files g ON g.path=d.path
                            WHERE (d.role IN ('definition','alias_definition') OR (d.role='package_definition'
                  AND substr(d.path,1,instr(d.path,'/')) != substr(r.path,1,instr(r.path,'/')))) AND r.role IN ('py_calls','py_receiver','py_argument','py_result') AND {side}.node=?
                            ORDER BY r.path,r.line,d.path,d.line LIMIT 5001""",
            (node,),
        )
        for src, rel, dst, *location in rows:
            if rel == "py_result":
                src, dst = dst, src
            yield (src, rel, dst, *location)
