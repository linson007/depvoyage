"""Bounded intraprocedural Python flow graphs. Edges describe possible normal execution."""

import ast
import json
from collections import defaultdict, deque


class Unsupported(Exception):
    pass


def reachable(edges, start):
    seen = set()
    todo = [start]
    while todo:
        n = todo.pop()
        if n not in seen:
            seen.add(n)
            todo.extend(edges[n])
    return seen


def dominators(nodes, predecessors, root):
    dom = {n: {n} if n == root else nodes.copy() for n in nodes}
    changed = True
    while changed:
        changed = False
        for n in sorted(nodes - {root}):
            updated = {n} | set.intersection(*(dom[p] for p in predecessors[n]))
            if updated != dom[n]:
                changed = True
                dom[n] = updated
    return dom


def analyse(fn):
    """Build a CFG backwards from exit 0. Entry 1 defines the parameters."""
    statements = {0: None, 1: fn}
    edges = {0: {}}
    kinds = {}
    writes = {0: set(), 1: {a.arg for a in ast.iter_child_nodes(fn.args) if isinstance(a, ast.arg)}}
    reads = defaultdict(set)

    def block(body, after, loop=None):
        for stmt in reversed(body):
            if len(statements) >= 130:
                raise Unsupported("statement limit")
            n = len(statements)
            statements[n] = stmt
            expr = stmt
            if isinstance(stmt, (ast.If, ast.While)):
                expr = stmt.test
                inner = loop
                follow = after
                if isinstance(stmt, ast.While):
                    inner = (n, after)
                    follow = n
                edges[n] = {"true": block(stmt.body, follow, inner), "false": block(stmt.orelse, after, loop)}
            elif isinstance(stmt, (ast.For, ast.AsyncFor)) and isinstance(stmt.target, ast.Name):
                # Evaluate the iterable once. A zero-trip loop leaves a previous binding intact.
                if len(statements) > 128:
                    raise Unsupported("statement limit")
                expr = stmt.iter
                test, bind = n + 1, n + 2
                statements[test] = statements[bind] = stmt
                kinds.update({n: "iterable", test: "advance", bind: "bind"})
                writes[test], writes[bind] = set(), {stmt.target.id}
                edges[n] = {"next": test}
                edges[test] = {"true": bind, "false": block(stmt.orelse, after, loop)}
                edges[bind] = {"next": block(stmt.body, test, (test, after))}
            elif isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                if stmt.value is None:
                    raise Unsupported("annotation without assignment")
                writes[n] = {stmt.target.id}
                expr = stmt.value
                edges[n] = {"next": after}
            elif isinstance(stmt, (ast.Return, ast.Raise)):
                edges[n] = {"exit": 0}
            elif isinstance(stmt, (ast.Break, ast.Continue)) and loop:
                edges[n] = {"jump": loop[int(isinstance(stmt, ast.Break))]}
            elif isinstance(stmt, (ast.Assign, ast.AugAssign, ast.Expr, ast.Pass)):
                edges[n] = {"next": after}
            else:
                raise Unsupported(type(stmt).__name__)
            writes.setdefault(n, set())
            for part in ast.walk(expr):
                if isinstance(part, (ast.NamedExpr, ast.comprehension, ast.Lambda, ast.Yield, ast.YieldFrom)):
                    raise Unsupported(type(part).__name__)
                if isinstance(part, ast.Name):
                    (writes[n] if isinstance(part.ctx, ast.Store) else reads[n]).add(part.id)
            if isinstance(stmt, ast.AugAssign) and isinstance(stmt.target, ast.Name):
                reads[n].add(stmt.target.id)
            after = n
        return after

    edges[1] = {"next": block(fn.body, 0)}
    locations = {
        n: (stmt.lineno if stmt else fn.end_lineno, kinds.get(n, type(stmt).__name__))
        for n, stmt in statements.items()
    }
    return solve(edges, writes, reads, locations)


def solve(edges, writes, reads, locations):
    """Shared fixed-point analysis. Node zero is exit and node one is entry."""
    succ = {n: set(dest.values()) for n, dest in edges.items()}
    nodes = reachable(succ, 1)
    if len(set.union(*writes.values(), *reads.values())) > 128:
        raise Unsupported("name limit")
    pred = defaultdict(set)
    for n in nodes:
        for dst in succ[n]:
            pred[dst].add(n)
    if reachable(pred, 0) != nodes:
        raise Unsupported("no exit")
    dom = dominators(nodes, pred, 1)
    post = dominators(nodes, succ, 0)
    controls = defaultdict(list)
    regions = []
    for n in sorted(nodes):
        if len(succ[n]) < 2:
            continue
        join = max(post[n] - {n}, key=lambda k: len(post[k]))
        for label, dst in edges[n].items():
            for child in post[dst] - (post[n] - {n}):
                controls[child].append([n, label])
        members = {k for k in nodes if n in dom[k] and join in post[k] and k != join}
        if all(not (pred[k] - members) for k in members - {n}) and set.union(
            *(succ[k] for k in members)
        ) - members == {join}:
            regions.append(dict(entry=n, exit=join, members=sorted(members)))
    for region in regions:
        outer = [r for r in regions if set(region["members"]) < set(r["members"])]
        region["parent"] = min(outer, key=lambda r: len(r["members"]))["entry"] if outer else None

    # A definition is a (local name, statement id) pair. Join by union, kill on assignment.
    outgoing = {n: set() for n in nodes}
    work = deque(sorted(nodes))
    while work:
        n = work.popleft()
        incoming = set().union(*(outgoing[p] for p in pred[n]))
        updated = {(v, i) for v, i in incoming if v not in writes[n]} | {(v, n) for v in writes[n]}
        if updated != outgoing[n]:
            outgoing[n] = updated
            work.extend(sorted(succ[n]))
    rows = []
    for n in sorted(nodes):
        incoming = set().union(*(outgoing[p] for p in pred[n]))
        data = sorted([v, i] for v, i in incoming if v in reads[n])
        line, kind = locations[n]
        rows.append(
            dict(
                id=n,
                kind=kind if n > 1 else ("entry" if n else "exit"),
                line=line,
                successors=edges[n],
                writes=sorted(writes[n]),
                definitions=data,
                controls=controls[n],
            )
        )
    return dict(nodes=rows, regions=regions)


def graphs(tree):
    for fn in ast.walk(tree):
        if isinstance(fn, (ast.FunctionDef, ast.AsyncFunctionDef)):
            try:
                result = analyse(fn)
            except (Unsupported, RecursionError) as exc:
                result = {"unsupported": str(exc) or "recursion limit"}
            data = json.dumps(result, separators=(",", ":"))
            if len(data) > 131072:
                data = '{"unsupported":"result limit"}'
            yield fn.lineno, fn.end_lineno, fn.name, data


def inspect_flow(db, path, line):
    row = db.execute(
        """SELECT start,end,name,body,digest FROM flows JOIN files USING(path)
                        WHERE path=? AND start<=? AND end>=? ORDER BY start DESC LIMIT 1""",
        (path, line, line),
    ).fetchone()
    if not row:
        raise ValueError("No visible indexed function at this location")
    start, end, name, body, digest = row
    return dict(
        path=path,
        start=start,
        end=end,
        name=name,
        digest=digest,
        scope="possible local statement flow, explicit exits only",
        **json.loads(body),
    )
