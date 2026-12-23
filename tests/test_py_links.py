import ast
import hashlib
import sqlite3
import symtable
import tempfile
import tracemalloc
import unittest
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, graph, py_links

CLIENT = """from .money import convert as normalize

def refund(total):
    amount = normalize(value=total)
    requests.post("https://billing.example/refund",json=amount)
"""
HELPER = """def convert(value):
    return value * 100
"""
CALLER = "python:shop/api.py.refund"
TARGET = "python:shop/money.py.convert"


class LocalVersions(unittest.TestCase):
    def test_default_comprehension_shares_function_name_and_line(self):
        for name, default in (
            ("listcomp", "[i for i in items]"),
            ("setcomp", "{i for i in items}"),
            ("dictcomp", "{i: i for i in items}"),
            # Generator expressions still have separate tables after inlining.
            ("genexpr", "(i for i in items)"),
        ):
            for builtin in ("len", "bool"):
                for parameter in (builtin, "other"):
                    with self.subTest(name=name, builtin=builtin, parameter=parameter):
                        source = f"""def {name}({parameter}, xs={default}):
    rows = [(a, b)]
    {builtin}(rows)
    for x, y in rows: pass
"""
                        tree = ast.parse(source)
                        module = symtable.symtable(source, "example.py", "exec")
                        literals = {}
                        py_links.local_versions(tree, literals=literals, module=module)
                        assignment, _, loop = tree.body[0].body
                        expected = None if parameter == builtin else assignment.value
                        self.assertIs(literals[loop], expected)

    def test_reaching_literal_nested_builtins(self):
        # Exercise the read check independently of local_versions' syntax filter.
        for read, safe in (
            ("(lambda len: len(other))(mutate)", True),
            ("(lambda len: len(rows))(mutate)", False),
            ("[len(rows) for len in callbacks]", False),
            ("(lambda bool: bool(other))(mutate)", True),
            ("(lambda bool: bool(rows))(mutate)", False),
            ("[bool(rows) for bool in callbacks]", False),
        ):
            with self.subTest(read=read):
                assignment, check, nested, loop = ast.parse(f"""rows = [(a, b)]
len(rows)
{read}
for x, y in rows: pass
""").body
                block = [assignment, check, nested, loop]
                literal = py_links.reaching_literal(
                    loop, 0, 3, {0: block}, {}, {assignment: assignment.targets[0]}, {"len", "bool"}
                )
                self.assertIs(literal, assignment.value if safe else None)

    def test_comprehension_versions(self):
        tree = ast.parse("""def run(items, flag):
    items = source
    flag = enabled
    result = {items: v for items in items for v in items if flag}
    return items
""")
        versions = py_links.local_versions(tree)
        comp = tree.body[0].body[2].value
        first, second = comp.generators
        self.assertEqual(versions[first.iter], ("items@2.4",))
        self.assertEqual(versions[second.ifs[0]], ("flag@3.4",))
        self.assertEqual(versions[tree.body[0].body[3].value], ("items@2.4",))
        for node in (first.target, second.iter, second.target, comp.key, comp.value):
            self.assertNotIn(node, versions)

    def test_async_comprehension_in_loop_header(self):
        tree = ast.parse("""async def run(xs):
    xs = source
    await pause()
    for a in [xs async for xs in xs]:
        break
        dead(xs)
    return xs
""")
        dead = set()
        versions = py_links.local_versions(tree, dead)
        _, _, loop, result = tree.body[0].body
        self.assertEqual(dead, {loop.body[1]})
        self.assertEqual(versions[loop.iter.generators[0].iter], ("xs@2.4",))
        self.assertNotIn(loop.iter.elt, versions)
        self.assertEqual(versions[result.value], ("xs@2.4",))

    def test_lambda_parameter_is_not_a_local_version(self):
        tree = ast.parse("""def run(a):
    a = other
    callback = lambda a=a: a
    return a
""")
        versions = py_links.local_versions(tree)
        callback = tree.body[0].body[1].value
        self.assertEqual(versions[callback.args.defaults[0]], ("a@2.4",))
        self.assertNotIn(callback.body, versions)

    def test_lambda_capture_can_observe_later_writes(self):
        tree = ast.parse("""def run(a):
    callback = lambda: a
    a = other
    return callback()
""")
        versions = py_links.local_versions(tree)
        self.assertCountEqual(versions[tree.body[0].body[0].value.body], ("a", "a@3.4"))

    def test_wide_loop(self):
        for header in ("while active:", "for item in active:", "for a, [b, *rest] in active:",
                       "async for item in active:", "async for a, [b, *rest] in active:"):
            with self.subTest(header=header):
                self.check_wide_loop(header)

    def check_wide_loop(self, header):
        count = 256
        source = ["async def run(active):" if header.startswith("async ") else "def run(active):"]
        source.extend(f"    x{i} = 0" for i in range(count))
        source.append("    " + header)
        source.extend(f"        x{i} = x{i} + 1" for i in range(count))
        tree = ast.parse("\n".join(source))
        # Exclude parsing. Per-statement maps of all locals exceed this
        # budget even at this modest size.
        tracing = tracemalloc.is_tracing()
        if not tracing:
            tracemalloc.start()
        try:
            versions = py_links.local_versions(tree)
            if not tracing:
                self.assertLess(tracemalloc.get_traced_memory()[1], 8 * 1024 * 1024)
        finally:
            if not tracing:
                tracemalloc.stop()
        body = tree.body[0].body
        for initial, update in zip(body, body[-1].body):
            self.assertCountEqual(versions[update.value.left], [
                versions[initial.targets[0]][0], versions[update.targets[0]][0]
            ])

    def test_async_for_rebinds_in_order_and_carries_awaited_writes(self):
        tree = ast.parse("""async def run(rows, x, rest, total):
    async for x, [x, *rest] in rows:
        await use(x, rest, total)
        rows = other
        x = replacement
        if retry:
            total = await first()
            continue
        total = await second()
    return rows, x, rest, total
""")
        versions = py_links.local_versions(tree)
        loop, result = tree.body[0].body
        self.assertNotIn(loop.iter, versions)
        self.assertEqual(versions[loop.target.elts[0]], ("x@2.14",))
        x, rest, total = loop.body[0].value.value.args
        self.assertEqual(versions[x], ("x@2.18",))
        self.assertEqual(versions[rest], ("rest@2.22",))
        carried = ["total", "total@7.12", "total@9.8"]
        self.assertCountEqual(versions[total], carried)
        for read, expected in zip(result.value.elts, (
            ["rows", "rows@4.8"], ["x", "x@5.8"], ["rest", "rest@2.22"], carried
        )):
            self.assertCountEqual(versions[read], expected)

    def test_for_target_and_carried_writes(self):
        tree = ast.parse("""def run(items, item, x):
    for item in items:
        use(item, x)
        items = other
        if retry:
            x = first
            continue
        x = second
        item = replacement
    return item, x, items
""")
        versions = py_links.local_versions(tree)
        loop, result = tree.body[0].body
        self.assertNotIn(loop.iter, versions)
        self.assertEqual(versions[loop.target], ("item@2.8",))
        item, x = loop.body[0].value.args
        self.assertEqual(versions[item], ("item@2.8",))
        self.assertCountEqual(versions[x], ["x", "x@6.12", "x@8.8"])
        item, x, items = result.value.elts
        self.assertCountEqual(versions[item], ["item", "item@2.8", "item@9.8"])
        self.assertCountEqual(versions[x], ["x", "x@6.12", "x@8.8"])
        self.assertCountEqual(versions[items], ["items", "items@4.8"])

    def test_unpack_reaching_writes(self):
        tree = ast.parse("""def run(x, tail, rows):
    for x, [y, (x, *tail)] in rows:
        use(x, tail)
        rows = other
        if retry:
            x = again
            continue
            dead(x)
        tail = done
        break
    else:
        use(x, tail)
    return x, tail, rows
""")
        dead = set()
        versions = py_links.local_versions(tree, dead)
        loop, result = tree.body[0].body
        self.assertEqual(dead, {loop.body[2].body[2]})
        self.assertNotIn(loop.iter, versions)
        first, nested = loop.target.elts
        last, star = nested.elts[1].elts
        self.assertEqual([versions[t] for t in (first, last, star.value)],
                         [("x@2.8",), ("x@2.16",), ("tail@2.20",)])
        self.assertEqual([versions[t] for t in loop.body[0].value.args],
                         [("x@2.16",), ("tail@2.20",)])
        exhausted, tail = loop.orelse[0].value.args
        self.assertEqual(versions[exhausted], ("x", "x@6.12"))
        self.assertEqual(versions[tail], ("tail", "tail@2.20"))
        self.assertEqual([versions[t] for t in result.value.elts], [
            ("x", "x@2.16", "x@6.12"), ("tail", "tail@2.20", "tail@9.8"),
            ("rows", "rows@4.8"),
        ])

    def test_unsupported_for_falls_back_for_whole_function(self):
        for header in ("for a, [b, *obj.c] in xs", "for a, [xs[0]] in xs", "for obj.a in xs", "for xs[0] in xs",
                       "async for a, [*obj.b] in xs", "async for a, xs[0] in xs",
                       "async for a in (ys := xs)", "async for a in (x for x in xs)", "for a in (ys := xs)",
                       "for a in [x async for obj.x in xs]", "for a in (x async for x in xs)",
                       "for a in (lambda: [x for x in xs])()", "for a in [x for x in xs if (y := x)]"):
            with self.subTest(header=header):
                tree = ast.parse(f"""async def run(xs):
    xs = source
    {header}:
        break
        dead(xs)
    return xs
""")
                dead = set()
                self.assertEqual(py_links.local_versions(tree, dead), {})
                self.assertFalse(dead)

    def test_continue_reaches_test_and_break_skips_else(self):
        tree = ast.parse("""def run(x):
    while x:
        if retry:
            x = 1
            continue
        x = 2
        break
    else:
        x = 3
    return x
""")
        versions = py_links.local_versions(tree)
        loop, result = tree.body[0].body
        self.assertCountEqual(versions[loop.test], ["x", "x@4.12"])
        self.assertCountEqual(versions[result.value], ["x@6.8", "x@9.8"])

    def test_entry_loop_stops_at_last_live_write(self):
        tree = ast.parse("""def run(x):
    while x:
        x = 1
        if stop:
            x = 2
            return x
        x = 3
    return x
""")
        versions = py_links.local_versions(tree)
        loop, result = tree.body[0].body
        for read in (loop.test, result.value):
            self.assertCountEqual(versions[read], ["x", "x@7.8"])
            self.assertNotIn("x@5.12", versions[read])


class PythonLinks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.root = Path(tmp.name)
        self.folder = self.root / "shop"
        self.folder.mkdir()
        self.api = self.folder / "api.py"
        self.api.write_text(CLIENT)
        self.helper = self.folder / "money.py"
        self.helper.write_text(HELPER)
        self.refresh()

    def refresh(self):
        result = engine.index(self.db, self.root)
        self.assertEqual(result["errors"], [])
        return result["reindexed"]

    def link(self, start=CALLER, end=TARGET):
        return graph.run(self.db, "find_path", node=start, end=end, direction="forward")

    def test_both_sites(self):
        result = self.link()
        self.assertTrue(result["path_found"])
        edge = result["evidence"][0]
        self.assertEqual(edge["line"], 4)
        self.assertEqual(edge["definition"]["path"], "shop/money.py")
        self.assertIn(
            "def convert", graph.run(self.db, "get_evidence", **edge["definition"])["untrusted_excerpt"]
        )
        self.assertTrue(self.link("value:" + CALLER + ":total", "value:" + TARGET + ":value")["path_found"])
        self.assertTrue(self.link(TARGET, "url:https://billing.example/refund")["path_found"])
        slice_ = graph.run(
            self.db, "code_slice", node="url:https://billing.example/refund", direction="backward"
        )
        self.assertEqual({r["path"] for r in slice_["regions"]}, {"shop/api.py", "shop/money.py"})

    def test_reassigned_import_argument_and_result(self):
        self.api.write_text("""from .money import convert

def refund(order):
    total = order.old
    total = order.current
    amount = convert(total)
    requests.post("https://billing.example/refund", json=amount)
    amount = order.future
""")
        self.refresh()
        result = graph.run(
            self.db, "code_slice", node="url:https://billing.example/refund", direction="backward"
        )
        self.assertIn("order.current", str(result))
        self.assertNotIn("order.old", str(result))
        self.assertNotIn("order.future", str(result))
        links = {e["relation"] for e in result["evidence"] if e["line"] == 6}
        self.assertTrue({"py_argument", "py_result"} <= links)

    def test_annotated_import_result(self):
        source = CLIENT.replace("amount = normalize(value=total)", "amount: int = normalize(total)")
        source += "    amount = 0\n"
        self.api.write_text(source)
        self.refresh()
        result = graph.run(
            self.db, "code_slice", node="url:https://billing.example/refund", direction="backward"
        )
        edges = [e for e in result["evidence"] if e["relation"] == "py_result"]
        self.assertEqual(
            [(e["source"], e["target"], e["line"]) for e in edges],
            [(TARGET, f"value:{CALLER}:amount@4.4", 4)],
        )

        # A call in the annotation does not supply the assigned value.
        self.api.write_text(source.replace("int = normalize(total)", "normalize(total) = total"))
        self.refresh()
        self.assertFalse(self.link(TARGET, "url:https://billing.example/refund")["path_found"])

    def test_only_callee_changes(self):
        self.helper.write_text(HELPER.replace("convert", "renamed"))
        self.assertEqual(self.refresh(), 1)
        self.assertFalse(self.link()["path_found"])
        self.helper.write_text(HELPER.replace("value", "cents"))
        self.assertEqual(self.refresh(), 1)
        self.assertTrue(self.link()["path_found"])
        self.assertFalse(self.link("value:" + CALLER + ":total", "value:" + TARGET + ":value")["path_found"])
        self.helper.unlink()
        self.refresh()
        self.assertFalse(self.link()["path_found"])

    def test_comprehension_import_in_outer_iterable(self):
        self.api.write_text("""from .money import convert
def refund(total):
    total = adjusted
    return [convert(total) for convert in convert(total)]
""")
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT role, node, line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
        ), [("py_calls", CALLER, 4), ("py_argument", "value:" + CALLER + ":total@3.4", 4)])

    def test_comprehension_import_scopes(self):
        self.api.write_text("""from .money import convert as scale
import money as m
def refund(total, rows):
    total = adjusted
    values = [
        scale(item.price)
        for item, [key, *rest] in rows
        if m.convert(value=total)
        for part in scale(key)
        if scale(value=rest)
    ]
    values: set = {
        m.convert(total)
        for item in rows if dynamic(item)
    }
    return {
        scale(total):
        m.convert(value=total)
        for item in rows
    }
""")
        prefix = "value:" + CALLER + ":"
        expected = [("py_calls", CALLER, line) for line in (6, 8, 9, 10, 13, 17, 18)]
        expected.extend(("py_argument", prefix + "total@4.4", line) for line in (8, 13, 17, 18))
        expected.extend([("py_result", prefix + "values@5.4", 6),
                         ("py_result", prefix + "values@12.4", 13),
                         ("py_result", CALLER, 17), ("py_result", CALLER, 18)])
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
        ), expected)

    def test_comprehension_import_result_limits(self):
        self.api.write_text("""from .money import convert as scale
async def refund(rows):
    values = [scale(x) async for x in scale(rows) if scale(x)]
    return [
        wrap(scale(rows))
        for item in rows
        if (lambda scale: scale(rows))(item)
    ]
""")
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
        ), [("py_calls", CALLER, 3)] * 3 + [
            ("py_argument", "value:" + CALLER + ":rows", 3),
            ("py_result", "value:" + CALLER + ":values", 3),
            ("py_calls", CALLER, 5),
            ("py_argument", "value:" + CALLER + ":rows", 5),
        ])

    def test_async_unsupported_target_only_visits_first_iterable(self):
        self.api.write_text("""from .money import convert as scale
async def refund(rows, obj):
    rows = adjusted
    return [
        await scale(rows)
        async for obj.item in scale(rows)
        if await scale(rows)
    ]
""")
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
        ), [("py_calls", CALLER, 6), ("py_argument", "value:" + CALLER + ":rows", 6)])

    def test_mixed_async_comprehension_bindings(self):
        self.api.write_text("""from .money import convert as scale
import money as m
async def refund(total, rows):
    total = initial
    values = [
        await m.convert(value=total)
        for item in scale(total)
        if await m.convert(item.price)
        async for scale, [rows, *rest] in m.convert(value=total)
        if scale(total)
        if m.convert(rows.price)
    ]
    total = await adjust(total)
    values: set = {
        await wrap(m.convert(total))
        async for item in scale(total)
        for part in await m.convert(value=total)
        if await scale(part)
    }
    return {
        scale(total):
        await m.convert(value=total)
        async for item in rows
        if await wrap(scale(total))
    }
""")
        self.assertEqual(self.refresh(), 1)
        symbol = "shop/money.convert"
        prefix = "value:" + CALLER + ":"
        expected = [(symbol, "py_calls", CALLER, line)
                    for line in (6, 7, 8, 9, 11, 15, 16, 17, 18, 21, 22, 24)]
        for line in (6, 7, 9, 15, 16, 17, 21, 22, 24):
            slot = "#value" if line in (6, 9, 17, 22) else "#0"
            arg = "total@4.4" if line < 13 else "total@13.4"
            expected.append((symbol + slot, "py_argument", prefix + arg, line))
        expected.extend([(symbol, "py_result", prefix + "values@5.4", 6),
                         (symbol, "py_result", CALLER, 21),
                         (symbol, "py_result", CALLER, 22)])
        self.assertCountEqual(self.db.execute(
            "SELECT symbol,role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
        ), expected)

    def test_nested_comprehension_import_shadowing(self):
        self.api.write_text("""from .money import convert as scale
import money as m
def refund(total, rows):
    return [
        [m.convert(total) for m in scale(total) if m.convert(item)]
        for item, total in rows
        if [scale(item) for scale in rows]
        if m.convert(total.price)
        if [m.convert(item) for x in rows for m in m.convert(rows)]
    ]
""")
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
        ), [("py_calls", CALLER, 5), ("py_calls", CALLER, 8)])

    def test_comprehension_target_does_not_hide_sibling_import(self):
        source = """from .money import convert as scale
def refund(rows):
    [scale(x) for scale, x in rows]
    return [scale(x) for x in rows]
"""
        for edit, expected in (
            (source, [("py_calls", CALLER, 4), ("py_result", CALLER, 4)]),
            (source.replace("refund(rows)", "refund(rows, scale)"), []),
            (source + "    scale = replacement\n", []),
        ):
            self.api.write_text(edit)
            self.assertEqual(self.refresh(), 1)
            self.assertCountEqual(self.db.execute(
                "SELECT role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
            ), expected)

    def test_sibling_import_with_nested_bindings(self):
        for nested, resolves in (
            ("def helper(): scale = replacement", True),
            ("async def helper(): scale = replacement", True),
            ("class Helper: scale = replacement", True),
            ("helper = lambda: (scale := replacement)", True),
            ("def helper(value=(scale := replacement)): pass", False),
        ):
            with self.subTest(nested=nested):
                self.api.write_text(f"""from .money import convert as scale
def refund(rows):
    [scale(x) for scale, x in rows]
    {nested}
    return [scale(x) for x in rows]
""")
                self.assertEqual(self.refresh(), 1)
                self.assertCountEqual(self.db.execute(
                    "SELECT role,node,line FROM bindings WHERE path='shop/api.py' AND role NOT IN ('definition','imports_symbol')"
                ), [("py_calls", CALLER, 5), ("py_result", CALLER, 5)] if resolves else [])

    def test_comprehension_import_refresh(self):
        source = """from .money import convert as scale
import money as m
def refund(total, rows):
    total = adjusted
    amounts = [
        m.convert(value=total)
        for item, [key, *rest] in rows
        if scale(total)
    ]
    return amounts
"""
        self.check_comprehension_refresh(source)

    def test_async_comprehension_import_refresh(self):
        self.check_comprehension_refresh("""from .money import convert as scale
import money as m
async def refund(total, rows):
    total = await adjust(total)
    amounts = [
        await m.convert(value=total)
        async for row in rows
        if await scale(total)
        for item, [key, *rest] in row
    ]
    return amounts
""")

    def check_comprehension_refresh(self, source):
        shadow = source.replace("item, [key, *rest]", "scale, [key, *m]")
        self.api.write_text(source)
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(HELPER)
        self.assertEqual(self.refresh(), 3)

        def check(folder, code):
            caller = CALLER.replace("shop", folder)
            target = TARGET.replace("shop", folder)
            path = folder + "/api.py"
            arg = "value:" + caller + ":total@4.4"
            result = "value:" + caller + ":amounts"
            symbol = folder + "/money.convert"
            expected = [(symbol, "py_calls", caller, 6),
                        (symbol + "#value", "py_argument", arg, 6),
                        (symbol, "py_result", result, 6),
                        (symbol, "py_calls", caller, 8),
                        (symbol + "#0", "py_argument", arg, 8)]
            self.assertCountEqual(self.db.execute(
                "SELECT symbol,role,node,line FROM bindings WHERE path=? AND role NOT IN ('definition','imports_symbol')",
                (path,)
            ), expected if code == source else [])
            evidence = []
            for start, direction in ((arg, "forward"), (result, "backward")):
                edges = graph.run(self.db, "code_slice", node=start, direction=direction)["evidence"]
                evidence.append(edges)
                links = [e for e in edges if e["relation"] in ("py_argument", "py_result")]
                self.assertCountEqual([(e["source"], e["target"], e["line"]) for e in links],
                                      [(arg, "value:" + target + ":value", 6),
                                       (arg, "value:" + target + ":value", 8),
                                       (target, result, 6)] if code == source else [])
                for edge in links:
                    self.assertEqual((edge["path"], edge["digest"]),
                                     (path, hashlib.sha256(code.encode()).hexdigest()))
                    self.assertEqual(edge["definition"], {
                        "path": folder + "/money.py", "line": 1,
                        "digest": hashlib.sha256(HELPER.encode()).hexdigest(),
                    })
            return evidence

        sibling = check("other", source)
        original = check("shop", source)
        for code in (shadow, source):
            self.api.write_text(code)
            with patch.object(engine, "extract", wraps=engine.extract) as extract:
                self.assertEqual(self.refresh(), 1)
                self.assertEqual([c.args[0] for c in extract.call_args_list], ["shop/api.py"])
            current = check("shop", code)
            if code == source:
                self.assertEqual(current, original)
            self.assertEqual(check("other", source), sibling)
            self.assert_clean_rebuild()

    def test_alias_and_shadow(self):
        self.api.write_text(
            CLIENT.replace("from .money import convert as normalize", "import money as m").replace(
                "normalize(value=total)", "m.convert(total)"
            )
        )
        self.refresh()
        self.assertTrue(self.link()["path_found"])
        self.api.write_text(CLIENT.replace("refund(total)", "refund(total,normalize)"))
        self.refresh()
        self.assertFalse(self.link()["path_found"])
        self.api.write_text(CLIENT)
        self.refresh()
        graph.restrict(self.db, ["other"])
        self.assertFalse(self.link()["path_found"])

    def test_loop_imports_scoped_refresh(self):
        source = """from .money import convert

def refund(total, order):
    amount = order.base
    while order.more:
        amount: int = convert(value=total)
        if order.stop:
            total = order.invalid
            raise ValueError(total)
            amount = convert(total)
        total = order.next
    return amount
    convert(order.dead)
"""
        self.api.write_text(source)
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(HELPER)
        self.assertEqual(self.refresh(), 3)

        def check(folder, code, arguments):
            caller = CALLER.replace("shop", folder)
            target = TARGET.replace("shop", folder)
            prefix = "value:" + caller + ":"
            edges = graph.run(self.db, "code_slice", node=caller, direction="backward")["evidence"]
            self.assertEqual({e["path"] for e in edges}, {folder + "/api.py", folder + "/money.py"})
            self.assertEqual(
                {e["source"] for e in edges if e["line"] == 12},
                {prefix + "amount@4.4", prefix + "amount@6.8"},
            )
            links = [e for e in edges if e["relation"].startswith("py_")]
            self.assertEqual(
                {(e["source"], e["target"]) for e in links},
                {(target, prefix + "amount@6.8"), (caller, target)}
                | {(prefix + name, "value:" + target + ":value") for name in arguments},
            )
            for edge in links:
                self.assertEqual((edge["line"], edge["digest"]), (6, hashlib.sha256(code.encode()).hexdigest()))
                self.assertEqual(edge["definition"], {
                    "path": folder + "/money.py", "line": 1,
                    "digest": hashlib.sha256(HELPER.encode()).hexdigest(),
                })
            calls = self.db.execute(
                "SELECT line FROM bindings WHERE node=? AND role='py_calls'", (caller,)
            )
            self.assertEqual(list(calls), [(6,)])

        check("shop", source, {"total", "total@11.8"})
        start = "value:" + CALLER + ":order.next"
        forward = graph.run(self.db, "code_slice", node=start, direction="forward")["evidence"]
        self.assertEqual({e["line"] for e in forward}, {11, 6, 2, 12})
        self.assertIn(CALLER, {e["target"] for e in forward})
        self.assertNotIn("other/", str(forward))

        edited = source.replace("total = order.next", "pass")
        self.api.write_text(edited)
        self.assertEqual(self.refresh(), 1)
        check("shop", edited, {"total"})
        check("other", source, {"total", "total@11.8"})
        self.assertFalse(self.link(start, "value:" + TARGET + ":value")["path_found"])
        self.assert_clean_rebuild()

    def assert_clean_rebuild(self):
        clean = sqlite3.connect(":memory:")
        self.addCleanup(clean.close)
        self.assertEqual(engine.index(clean, self.root)["errors"], [])
        for table in ("files", "edges", "bindings", "regions", "excerpts", "words"):
            sql = f"SELECT * FROM {table}"
            self.assertEqual(sorted(self.db.execute(sql)), sorted(clean.execute(sql)), table)

    def test_loop_exit_refresh_removes_dead_import(self):
        self.check_exit_refresh("while order.more:")

    def test_imported_iterable_uses_incoming_parameter(self):
        self.api.write_text("""from .money import convert

def refund(total):
    for total in convert(total):
        if total:
            continue
        break
    return total
""")
        self.assertEqual(self.refresh(), 1)
        prefix = "value:" + CALLER + ":"
        self.assertCountEqual(self.db.execute(
            "SELECT role, node, line FROM bindings WHERE path='shop/api.py' AND role LIKE 'py_%'"
        ), [("py_calls", CALLER, 4), ("py_argument", prefix + "total", 4),
            ("py_result", prefix + "total@4.8", 4)])
        self.assertTrue(self.link(TARGET, prefix + "total@4.8")["path_found"])

    def test_async_imported_iterable_binds_each_target(self):
        self.api.write_text("""from .money import convert

async def refund(total):
    async for total, [fee, *rest] in convert(total):
        await use(total, fee, rest)
        continue
    return total
""")
        self.assertEqual(self.refresh(), 1)
        prefix = "value:" + CALLER + ":"
        self.assertCountEqual(self.db.execute(
            "SELECT role, node, line FROM bindings WHERE path='shop/api.py' AND role LIKE 'py_%'"
        ), [("py_calls", CALLER, 4), ("py_argument", prefix + "total", 4),
            ("py_result", prefix + "total@4.14", 4), ("py_result", prefix + "fee", 4),
            ("py_result", prefix + "rest", 4)])

    def test_awaited_iterable_refresh(self):
        helper = """async def convert(value, *, rate):
    return value, rate
"""
        source = """from .money import convert as fetch

async def refund(total, order):
    rate = order.rate
    async for total, [total, *rest] in await (
        fetch(total, rate=rate)
    ):
        rate = order.next
        continue
    for item in await fetch(total, rate=order.rate):
        pass
    return total
"""
        wrapped = source.replace("in await (", "in wrap(await (").replace("    ):", "    )):")

        def expected_edges(caller, factory, prefix, param, direct):
            expected = [(caller, "py_calls", factory, line) for line in (6, 10)]
            expected.extend([
                (prefix + "total", "py_argument", param + "value", 6),
                (prefix + "rate@4.4", "py_argument", param + "rate", 6),
                (prefix + "total", "py_argument", param + "value", 10),
                (prefix + "total@5.22", "py_argument", param + "value", 10),
                (prefix + "order.rate", "py_argument", param + "rate", 10),
                (factory, "py_result", prefix + "item", 10),
            ])
            if direct:
                expected.extend((factory, "py_result", prefix + name, 6)
                                for name in ("total@5.14", "total@5.22", "rest"))
            return expected

        self.check_await_refresh(helper, source, wrapped, expected_edges)

    def test_awaited_row_refresh(self):
        helper = """async def convert(value, *, rate):
    return value, rate
"""
        source = """from .money import convert as fetch

async def refund(total, order):
    rate = order.rate
    rows: list = [(await fetch(total, rate=rate), [
        await (
            fetch(total, rate=rate)
        ),
        await fetch(order.extra, rate=rate)])]
    total = order.next
    rate = order.next_rate
    for total, [total, *rest] in rows:
        return total
"""
        wrapped = source.replace("await (", "wrap(await (").replace("        ),", "        )),")

        def expected_edges(caller, factory, prefix, param, direct):
            expected = []
            for line, arg in ((5, "total"), (7, "total"), (9, "order.extra")):
                expected.extend([
                    (caller, "py_calls", factory, line),
                    (prefix + arg, "py_argument", param + "value", line),
                    (prefix + "rate@4.4", "py_argument", param + "rate", line),
                ])
            expected.extend([
                (factory, "py_result", prefix + "total@12.8", 5),
                (factory, "py_result", prefix + "rest", 9),
            ])
            if direct:
                expected.append((factory, "py_result", prefix + "total@12.16", 7))
            return expected

        self.check_await_refresh(helper, source, wrapped, expected_edges)

    def test_shared_row_refresh(self):
        helper = """async def convert(value, *, rate):
    return value, rate
"""
        source = """from .money import convert as fetch

async def refund(total, order):
    rate = order.rate
    rows = [(fetch(total, rate=rate), [
        await fetch(order.extra, rate=rate)])]
    total = order.next
    rate = order.next_rate
    for first, [second] in rows:
        pass
    for left, [right] in rows:
        pass
"""
        changed = source.replace("left, [right]", "left, right")

        def expected_edges(caller, factory, prefix, param, unpacked):
            edges = []
            for line, arg in ((5, "total"), (6, "order.extra")):
                edges.extend([
                    (caller, "py_calls", factory, line),
                    (prefix + arg, "py_argument", param + "value", line),
                    (prefix + "rate@4.4", "py_argument", param + "rate", line),
                ])
            edges.extend([
                (factory, "py_result", prefix + "first", 5),
                (factory, "py_result", prefix + "second", 6),
                (factory, "py_result", prefix + "left", 5),
            ])
            if unpacked:
                edges.append((factory, "py_result", prefix + "right", 6))
            return edges

        self.check_await_refresh(helper, source, changed, expected_edges)

    def test_nested_capture_refresh(self):
        self.check_nested_capture_refresh("pass", "part.clear()")

    def test_truth_test_capture_refresh(self):
        self.check_nested_capture_refresh("if part: pass", "alias = part or order")

    def test_identity_check_capture_refresh(self):
        self.check_nested_capture_refresh("if None is not part: pass",
                                          "if None is not part: expose(part)")

    def test_builtin_capture_shadow_refresh(self):
        self.check_nested_capture_refresh(
            "assert len(part)\n    if bool(part): pass",
            "assert len(part)\n    bool = order.check\n    if bool(part): pass",
        )

    def test_capture_filter_shadow_refresh(self):
        safe = "[i for i in order.items if len(part)]\n    {1 for j in order.items if bool(part)}"
        self.check_nested_capture_refresh(safe, safe.replace("for j in", "for bool in"))

    def test_capture_result_shadow_refresh(self):
        safe = "{len(part): bool(part) for item in order.items}"
        self.check_nested_capture_refresh(safe, safe.replace("for item in", "for bool in"))

    def test_capture_iterable_shadow_refresh(self):
        safe = "[j for i in order.items for j in (len(part), bool(part))]"
        self.check_nested_capture_refresh(safe, safe.replace("for i in", "for bool in"))

    def test_mixed_async_capture_shadow_refresh(self):
        safe = ("[len(part) for i in order.items async for j in order.stream if bool(part)]\n"
                "    {len(part): n async for k in order.stream for n in (bool(part),)}")
        self.check_nested_capture_refresh(safe, safe.replace("for k in", "for bool in"))

    def test_nested_async_capture_first_iterable_refresh(self):
        safe = ("[[len async for len in order.scan(len(part))] async for i in order.stream]\n"
                "    [[bool async for bool in order.scan(bool(part))] async for j in order.stream]")
        self.check_nested_capture_refresh(safe, safe.replace("for j in", "for bool in"))

    def test_nested_filter_later_async_target_refresh(self):
        safe = ("[j for i in order.items if [len async for len in order.scan(len(part))] "
                "async for j, tag in order.stream]\n"
                "    [k for i in order.items if [bool async for bool in order.scan(bool(part))] "
                "async for k, tag in order.stream]")
        self.check_nested_capture_refresh(safe, safe.replace("k, tag", "k, bool"))

    def test_nested_outer_first_iterable_to_filter_refresh(self):
        inner = "[bool async for bool in order.scan(bool(part))]"
        later = "async for j, bool in order.stream"
        self.check_nested_capture_refresh(
            f"[j for i in {inner} {later}]",
            f"[j for i in order.items if {inner} {later}]",
        )

    def check_nested_capture_refresh(self, safe, unsafe):
        helper = """async def convert(value, *, rate):
    return value, rate
"""
        source = """from .money import convert as fetch

async def refund(total, order):
    rate = order.rate
    rows = [(await fetch(total, rate=rate), [
        await fetch(order.extra, rate=rate)])]
    total = order.next
    rate = order.next_rate
    for first, part in rows:
        pass
    for left, [right] in rows:
        pass
"""
        source = source.replace("pass", safe, 1)
        changed = source.replace(safe, unsafe, 1)

        def expected_edges(caller, factory, prefix, param, positional):
            edges = [(factory, "py_result", prefix + "first", 5)]
            for line, arg, result in ((5, "total", "left"), (6, "order.extra", "right")):
                edges.extend([
                    (caller, "py_calls", factory, line),
                    (prefix + arg, "py_argument", param + "value", line),
                    (prefix + "rate@4.4", "py_argument", param + "rate", line),
                ])
                if positional:
                    edges.append((factory, "py_result", prefix + result, line))
            return edges

        self.check_await_refresh(helper, source, changed, expected_edges)

    def check_await_refresh(self, helper, source, wrapped, expected_edges):
        self.api.write_text(source)
        self.helper.write_text(helper)
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(helper)
        self.assertEqual(self.refresh(), 4)

        def check(folder, code):
            caller = CALLER.replace("shop", folder)
            factory = TARGET.replace("shop", folder)
            prefix = "value:" + caller + ":"
            param = "value:" + factory + ":"
            expected = expected_edges(caller, factory, prefix, param, code == source)
            edges = [edge for node in (factory, param + "value", param + "rate")
                     for edge in py_links.neighbors(self.db, node)]
            self.assertCountEqual(edges, [
                (src, rel, dst, folder + "/api.py", line, hashlib.sha256(code.encode()).hexdigest(),
                 folder + "/money.py", 1, hashlib.sha256(helper.encode()).hexdigest())
                for src, rel, dst, line in expected
            ])
            return edges

        sibling = check("other", source)
        check("shop", source)
        self.assert_clean_rebuild()
        for code in (wrapped, source):
            self.api.write_text(code)
            with patch.object(engine, "extract", wraps=engine.extract) as extract:
                self.assertEqual(self.refresh(), 1)
                self.assertEqual([c.args[0] for c in extract.call_args_list], ["shop/api.py"])
            check("shop", code)
            self.assertEqual(check("other", source), sibling)
            self.assert_clean_rebuild()

    def test_only_direct_awaited_factory_supplies_loop_result(self):
        self.api.write_text("""from .money import convert as fetch

async def refund(total):
    for item in await wrap(fetch(total)):
        pass
    async for row in (await fetch(total)).rows:
        pass
    for a, b in [(await fetch(total), total)]:
        pass
    for result in await fetch(
        fetch(total)
    ):
        pass
""")
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT node, line FROM bindings WHERE role='py_result'"
        ), [("value:" + CALLER + ":a", 8), ("value:" + CALLER + ":result", 10)])
        self.assertCountEqual(self.db.execute(
            "SELECT line FROM bindings WHERE role='py_calls'"
        ), [(4,), (6,), (8,), (10,), (11,)])

    def test_literal_unpack_import_refresh(self):
        source = """from .money import convert

def refund(total, fee):
    for total, [total, *rest] in [
        (fee, [convert(total), fee]),
        (convert(fee), [fee, convert(fee)]),
    ]:
        return total
    return total
"""
        self.api.write_text(source)
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(HELPER)
        self.assertEqual(self.refresh(), 3)

        def check(folder, code, swapped=False):
            path = folder + "/api.py"
            caller = CALLER.replace("shop", folder)
            target = TARGET.replace("shop", folder)
            prefix = "value:" + caller + ":"
            first, second = prefix + "total@4.8", prefix + "total@4.16"
            expected = {(first if swapped else second, 5), (first, 6), (prefix + "rest", 6)}
            self.assertCountEqual(self.db.execute(
                "SELECT node, line FROM bindings WHERE path=? AND role='py_result'", (path,)
            ), expected)
            digest = hashlib.sha256(code.encode()).hexdigest()
            evidence = []
            for node, direction in ((target, "forward"), (first, "backward"),
                                    (second, "backward"), (prefix + "rest", "backward")):
                edges = graph.run(self.db, "code_slice", node=node, direction=direction)["evidence"]
                evidence.append(edges)
                self.assertEqual({(e["source"], e["target"], e["line"], e["path"], e["digest"])
                                  for e in edges if e["relation"] == "py_result"},
                                 {(target, name, line, path, digest) for name, line in expected
                                  if direction == "forward" or name == node})
                if direction == "backward":
                    self.assertIn(("condition:" + caller + ":4:true", "controls", node),
                                  {(e["source"], e["relation"], e["target"]) for e in edges})
            self.assertEqual(list(self.db.execute(
                "SELECT node FROM bindings WHERE path=? AND role='py_argument' AND line=5", (path,)
            )), [(prefix + "total",)])
            return evidence

        check("shop", source)
        sibling = check("other", source)
        edited = source.replace("(fee, [convert(total), fee])", "(convert(total), [fee, fee])")
        self.api.write_text(edited)
        self.assertEqual(self.refresh(), 1)
        check("shop", edited, swapped=True)
        self.assertEqual(check("other", source), sibling)
        self.assert_clean_rebuild()

    def test_named_literal_import_refresh(self):
        source = """from .money import convert

def refund(total, fee):
    rows: list = [
        (fee, [convert(total), fee]),
    ]
    total = fee
    if fee and rows is not None and len(rows) and bool(rows):
        pass
    for total, [total, *rest] in rows:
        if rows and bool(rows) and len(rows): return total
"""
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(HELPER)
        self.api.write_text(source)
        self.assertEqual(self.refresh(), 3)

        def check(folder, code, column):
            path = folder + "/api.py"
            target = TARGET.replace("shop", folder)
            caller = CALLER.replace("shop", folder)
            prefix = "value:" + caller + ":"
            expected = [] if column is None else [(prefix + f"total@10.{column}", 5)]
            self.assertCountEqual(self.db.execute(
                "SELECT node, line FROM bindings WHERE path=? AND role='py_result'", (path,)
            ), expected)
            self.assertCountEqual(self.db.execute(
                "SELECT role, node, line FROM bindings WHERE path=? "
                "AND role IN ('py_calls', 'py_argument')", (path,)
            ), [("py_calls", caller, 5), ("py_argument", prefix + "total", 5)])
            digest = hashlib.sha256(code.encode()).hexdigest()
            call = self.link(caller, target)["evidence"][0]
            self.assertEqual((call["path"], call["line"], call["digest"]), (path, 5, digest))
            argument = prefix + "total"
            edges = graph.run(self.db, "code_slice", node=argument, direction="forward")["evidence"]
            arguments = [e for e in edges if e["relation"] == "py_argument"]
            self.assertEqual([(e["source"], e["target"], e["line"], e["path"], e["digest"])
                              for e in arguments],
                             [(argument, "value:" + target + ":value", 5, path, digest)])
            evidence = [call, arguments]
            for node in (target, prefix + "total@10.8", prefix + "total@10.16", prefix + "rest"):
                direction = "forward" if node == target else "backward"
                edges = graph.run(self.db, "code_slice", node=node, direction=direction)["evidence"]
                evidence.append(edges)
                self.assertEqual({(e["source"], e["target"], e["line"], e["path"], e["digest"])
                                  for e in edges if e["relation"] == "py_result"},
                                 {(target, name, line, path, digest) for name, line in expected
                                  if node in (target, name)})
            return evidence

        stable_sql = "SELECT * FROM bindings WHERE path='shop/api.py' AND role != 'py_result'"
        stable = list(self.db.execute(stable_sql))
        check("shop", source, 16)
        sibling = check("other", source, 16)
        swapped = source.replace("(fee, [convert(total), fee])", "(convert(total), [fee, fee])")
        ambiguous = swapped.replace("pass", "rows = [(fee, [total])]")
        escaped = source.replace("rows is not None", "rows is not None and expose(rows)")
        shadowed = source + "\nlen = custom\n"
        bool_shadowed = source + "\nbool = custom\n"
        unrelated = source.replace("pass", "callback = lambda len: len(fee)")
        captured = unrelated.replace("len(fee)", "len(rows)")
        parameter = source.replace("pass", "callback = lambda rows: rows")
        body = source.replace("return total", "callback = lambda: fee; return total")
        escaping = body.replace("lambda: fee", "lambda: expose(rows)")
        comp = source.replace("pass", "values = [v for v in fee if v]")
        exposed = comp.replace("if v]", "if expose(rows)]")
        for code, column in ((comp, 16), (exposed, None), (comp, 16),
                             (unrelated, 16), (captured, None), (unrelated, 16),
                             (parameter, 16), (body, 16), (escaping, None), (body, 16),
                             (shadowed, None), (source, 16), (bool_shadowed, None),
                             (source, 16), (escaped, None),
                             (source, 16), (swapped, 8), (ambiguous, None)):
            self.api.write_text(code)
            with patch.object(engine, "store_file", wraps=engine.store_file) as store:
                self.assertEqual(self.refresh(), 1)
                self.assertEqual([call.args[1] for call in store.call_args_list], ["shop/api.py"])
            self.assertCountEqual(self.db.execute(stable_sql), stable)
            check("shop", code, column)
            self.assertEqual(check("other", source, 16), sibling)
            self.assert_clean_rebuild()

    def test_named_import_fallback(self):
        for setup in ("if fee: rows = [(convert(total), fee)]",
                      "rows = [(convert(total), fee), unknown]",
                      "rows = [(convert(total), fee)]\n    rows.clear()",
                      "rows = [(convert(total), fee)]\n    expose(rows)"):
            self.api.write_text(f"""from .money import convert
def refund(total, fee):
    {setup}
    for x, y in rows:
        return x
""")
            self.assertEqual(self.refresh(), 1)
            self.assertCountEqual(self.db.execute(
                "SELECT role FROM bindings WHERE path='shop/api.py' AND role LIKE 'py_%'"
            ), [("py_calls",), ("py_argument",)], setup)

    def test_unknown_row_discards_partial_import_matches(self):
        self.api.write_text("""from .money import convert

def refund(total, rows):
    for key, amount in [(total, convert(total)), *rows]:
        return amount
""")
        self.assertEqual(self.refresh(), 1)
        self.assertCountEqual(self.db.execute(
            "SELECT role FROM bindings WHERE path='shop/api.py' AND role LIKE 'py_%'"
        ), [("py_calls",), ("py_argument",)])

    def test_unpack_import_refresh(self):
        source = """from .money import convert

def refund(total):
    for total, [total, *rest] in convert(total):
        break
        convert(rest)
    return total, rest
"""
        self.api.write_text(source)
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(HELPER)
        self.assertEqual(self.refresh(), 3)

        def check(folder, code, names):
            caller = CALLER.replace("shop", folder)
            target = TARGET.replace("shop", folder)
            prefix = "value:" + caller + ":"
            path = folder + "/api.py"
            results = {prefix + name for name in names}
            self.assertCountEqual(self.db.execute(
                "SELECT role, node, line FROM bindings WHERE path=? AND role LIKE 'py_%'", (path,)
            ), [("py_calls", caller, 4), ("py_argument", prefix + "total", 4)]
               + [("py_result", node, 4) for node in results])
            edges = graph.run(self.db, "code_slice", node=target, direction="forward")["evidence"]
            links = [e for e in edges if e["relation"] == "py_result"]
            self.assertEqual({e["target"] for e in links}, results)
            self.assertEqual({(e["path"], e["line"], e["digest"]) for e in links},
                             {(path, 4, hashlib.sha256(code.encode()).hexdigest())})
            return edges

        original = {"total@4.8", "total@4.16", "rest"}
        check("shop", source, original)
        sibling = check("other", source, original)
        edited = source.replace("total, [total, *rest]", "[key, *parts]").replace("rest", "parts")
        self.api.write_text(edited)
        self.assertEqual(self.refresh(), 1)
        check("shop", edited, {"key", "parts"})
        self.assertEqual(check("other", source, original), sibling)
        self.assert_clean_rebuild()

    def test_for_exit_refresh_removes_dead_import(self):
        self.check_exit_refresh("for item in order.items:")

    def test_async_for_exit_refresh(self):
        self.check_exit_refresh("async for item in order.items:")

    def check_exit_refresh(self, header):
        modifier = "async " if header.startswith("async ") else ""
        source = f"""from .money import convert

{modifier}def refund(total, order):
    {header}
        if order.retry:
            total = order.next
            continue
            convert(order.dead)
        pass
        amount = convert(total)
        break
        convert(order.dead)
    else:
        amount = order.default
    return amount
"""
        self.api.write_text(source)
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(source)
        (other / "money.py").write_text(HELPER)
        self.assertEqual(self.refresh(), 3)

        def evidence(folder):
            caller = CALLER.replace("shop", folder)
            return graph.run(self.db, "code_slice", node=caller, direction="backward")["evidence"]

        def check_live(folder):
            caller = CALLER.replace("shop", folder)
            target = TARGET.replace("shop", folder)
            prefix = "value:" + caller + ":"
            edges = evidence(folder)
            links = [e for e in edges if e["relation"].startswith("py_")]
            self.assertEqual({(e["relation"], e["source"], e["target"]) for e in links}, {
                ("py_calls", caller, target), ("py_result", target, prefix + "amount@10.8"),
                ("py_argument", prefix + "total", "value:" + target + ":value"),
                ("py_argument", prefix + "total@6.12", "value:" + target + ":value"),
            })
            self.assertEqual({(e["path"], e["line"], e["digest"]) for e in links},
                             {(folder + "/api.py", 10, hashlib.sha256(source.encode()).hexdigest())})
            self.assertEqual({e["source"] for e in edges if e["line"] == 15},
                             {prefix + "amount@10.8", prefix + "amount@14.8"})
            return edges

        def edit_caller(code):
            self.api.write_text(code)
            with patch.object(engine, "extract", wraps=engine.extract) as extract:
                self.assertEqual(self.refresh(), 1)
                self.assertEqual([c.args[0] for c in extract.call_args_list], ["shop/api.py"])
            self.assertEqual(evidence("other"), unchanged)
            self.assert_clean_rebuild()

        original = check_live("shop")
        unchanged = check_live("other")
        self.assertCountEqual(self.db.execute(
            "SELECT path, line FROM bindings WHERE role='py_calls'"
        ), [("shop/api.py", 10), ("other/api.py", 10)])
        edited = source.replace("        pass", "        continue")
        edit_caller(edited)
        self.assertEqual(list(self.db.execute(
            "SELECT role FROM bindings WHERE path='shop/api.py' AND role LIKE 'py_%'"
        )), [])
        edges = evidence("shop")
        self.assertEqual({e["source"] for e in edges if e["line"] == 15},
                         {"value:" + CALLER + ":amount@14.8"})
        self.assertEqual({e["digest"] for e in edges}, {hashlib.sha256(edited.encode()).hexdigest()})
        self.assertFalse(self.link("value:" + CALLER + ":total", "value:" + TARGET + ":value")["path_found"])
        self.assertFalse(self.link(TARGET, "value:" + CALLER + ":amount@10.8")["path_found"])
        self.assertEqual(list(self.db.execute(
            "SELECT path, line FROM bindings WHERE role='py_calls'"
        )), [("other/api.py", 10)])

        edit_caller(source)
        self.assertEqual(check_live("shop"), original)

    def test_loop_without_back_edge(self):
        self.api.write_text("""from .money import convert

def refund(total):
    amount = total
    while total:
        amount = convert(total)
        if total < 0:
            return total
        else:
            raise ValueError(amount)
        convert(total)
    return amount

def stopped(total):
    if total:
        return total
    else:
        raise ValueError(total)
    convert(total)
""")
        self.refresh()
        result = graph.run(self.db, "code_slice", node=CALLER, direction="backward")
        self.assertNotIn(TARGET, str(result))
        self.assertEqual({e["line"] for e in result["evidence"]}, {4, 5, 7, 8, 12})
        raised = graph.run(self.db, "code_slice", node=f"raise:{CALLER}:10", direction="backward")
        self.assertIn(TARGET, str(raised))
        calls = self.db.execute("SELECT line FROM bindings WHERE role='py_calls'")
        self.assertEqual(list(calls), [(6,)])
