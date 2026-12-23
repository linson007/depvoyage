import hashlib
import sqlite3
import tempfile
import textwrap
import unittest
from pathlib import Path

from depvoyage import engine, extractors, graph

CODE = """def run(order):
    price = order.amount
    unrelated = order.tracking
    if order.confirmed:
        if price > 0:
            requests.post("https://billing.example/charge", json=price)
    else:
        requests.post("https://other.example/log", json=unrelated)
"""


class SliceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.file = self.root / "shop" / "api.py"
        self.file.parent.mkdir()
        self.file.write_text(CODE)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        engine.index(self.db, self.root)

    def test_nested_dependencies(self):
        for node, direction in (
            ("url:https://billing.example/charge", "backward"),
            ("value:python:shop/api.py.run:order.amount", "forward"),
        ):
            result = graph.run(self.db, "code_slice", node=node, direction=direction)
            self.assertNotIn("other.example", str(result))
            self.assertNotIn("tracking", str(result))
            function = result["regions"][0]["children"][0]
            self.assertEqual(function["name"], "run")
            outer = function["children"][0]
            self.assertEqual((outer["kind"], outer["start"]), ("if", 4))
            inner = outer["children"][0]
            self.assertEqual(inner["start"], 5)
            lines = {result["evidence"][index]["line"] for index in inner["facts"]}
            self.assertIn(6, lines)

    def backward(self, endpoint):
        return graph.run(
            self.db, "code_slice", node="url:https://billing.example/" + endpoint, direction="backward"
        )

    def test_rebinding_preserves_earlier_uses_and_rhs(self):
        self.file.write_text("""def run(order):
    price = order.old
    requests.post("https://billing.example/before", json=price)
    price: int = order.current
    price = price + order.tax
    requests.post("https://billing.example/after", json=price)
    price = order.future
""")
        engine.index(self.db, self.root)
        before = self.backward("before")
        after = self.backward("after")
        self.assertIn("order.old", str(before))
        self.assertNotIn("order.current", str(before))
        self.assertIn("order.current", str(after))
        self.assertIn("order.tax", str(after))
        self.assertNotIn("order.old", str(after))
        self.assertNotIn("order.future", str(after))
        self.assertEqual({e["line"] for e in after["evidence"]}, {4, 5, 6})

    def test_exclusive_arms_and_join(self):
        self.file.write_text("""def run(order):
    price = order.old
    if order.member:
        price = order.discount
        requests.post("https://billing.example/member", json=price)
    else:
        price = order.standard
        requests.post("https://billing.example/guest", json=price)
    requests.post("https://billing.example/all", json=price)
""")
        engine.index(self.db, self.root)
        for endpoint, outcome, line, keep, drop in (
            ("member", "true", 5, "discount", "standard"),
            ("guest", "false", 8, "standard", "discount"),
        ):
            result = self.backward(endpoint)
            self.assertIn("order." + keep, str(result))
            self.assertNotIn("order." + drop, str(result))
            guard = "condition:python:shop/api.py.run:3:" + outcome
            controls = [e for e in result["evidence"] if e["relation"] == "controls"]
            self.assertEqual({e["source"] for e in controls}, {guard})
            self.assertIn(line, {e["line"] for e in controls})
            test = next(e for e in result["evidence"] if e["target"] == guard)
            self.assertEqual((test["path"], test["line"]), ("shop/api.py", 3))
        joined = self.backward("all")
        self.assertIn("order.discount", str(joined))
        self.assertIn("order.standard", str(joined))
        self.assertNotIn("order.old", str(joined))

    def test_partial_write_keeps_incoming_value(self):
        self.file.write_text("""def run(order):
    price = order.base
    if order.member:
        price = order.discount
    requests.post("https://billing.example/all", json=price)
""")
        engine.index(self.db, self.root)
        joined = self.backward("all")
        self.assertIn("order.base", str(joined))
        self.assertIn("order.discount", str(joined))

    def test_refresh_and_policy(self):
        self.file.write_text(CODE.replace("run", "replaced"))
        engine.index(self.db, self.root)
        self.assertIsNone(self.db.execute("SELECT 1 FROM regions WHERE name='run'").fetchone())
        graph.restrict(self.db, ["other"])
        result = graph.run(
            self.db, "code_slice", node="url:https://billing.example/charge", direction="backward"
        )
        self.assertEqual(result["regions"], [])
        with self.assertRaises(ValueError):
            graph.run(self.db, "code_slice", node="value:unknown", direction="both")

    def test_loop_carried_reads_and_terminating_arms(self):
        source = """def run(order):
    price = order.base
    while price:
        requests.post("https://billing.example/before", json=price)
        if order.stop:
            if order.reject:
                price = order.invalid
                raise ValueError(price)
            else:
                price = order.refund
                return price
            requests.post("https://billing.example/dead", json=price)
        price = order.transient
        price: int = order.current
    requests.post("https://billing.example/after", json=price)
"""
        self.file.write_text(source)
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        scope = "python:shop/api.py.run"
        prefix = "value:" + scope + ":"
        digest = hashlib.sha256(source.encode()).hexdigest()
        for endpoint, line in (("before", 4), ("after", 15)):
            edges = self.backward(endpoint)["evidence"]
            self.assertEqual(
                {e["source"] for e in edges if e["line"] == line and e["relation"] == "flows_to"},
                {prefix + "price@2.4", prefix + "price@14.8"},
            )
            self.assertEqual({e["line"] for e in edges} - {3}, {2, 14, line})
            self.assertEqual({(e["path"], e["digest"]) for e in edges}, {("shop/api.py", digest)})
        self.assertFalse(self.backward("dead")["evidence"])
        for field, lines in (("base", {2, 3, 4, 8, 11, 15}), ("current", {14, 3, 4, 8, 11, 15}),
                             ("invalid", {7, 8}), ("refund", {10, 11}), ("transient", {13})):
            edges = graph.run(self.db, "code_slice", node=prefix + "order." + field,
                              direction="forward")["evidence"]
            self.assertEqual({e["line"] for e in edges if e["relation"] == "flows_to"}, lines)
            if field in ("invalid", "refund"):
                self.assertFalse(any("billing.example" in e["target"] for e in edges))

    def check_loop_slices(self, source, reads, destinations):
        self.file.write_text(source)
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        prefix = "value:python:shop/api.py.run:"
        url = "url:https://billing.example/"
        digest = hashlib.sha256(source.encode()).hexdigest()
        for endpoint, (line, writes) in reads.items():
            edges = self.backward(endpoint)["evidence"]
            self.assertEqual(
                {e["source"] for e in edges if e["line"] == line and e["relation"] == "flows_to"},
                {prefix + "price@" + site for site in writes}, endpoint,
            )
            self.assertEqual({(e["path"], e["digest"]) for e in edges}, {("shop/api.py", digest)})
        for field, endpoints in destinations.items():
            edges = graph.run(self.db, "code_slice", node=prefix + "order." + field,
                              direction="forward")["evidence"]
            self.assertEqual({e["target"] for e in edges if e["target"].startswith(url)},
                             {url + endpoint for endpoint in endpoints}, field)
            self.assertEqual({e["digest"] for e in edges}, {digest})
        self.assertFalse(self.backward("dead")["evidence"])

    def test_loop_exit_writes(self):
        self.check_loop_slices("""def run(order):
    price = order.base
    while order.more:
        requests.post("https://billing.example/head", json=price)
        if order.retry:
            price = order.next
            continue
            requests.post("https://billing.example/dead", json=price)
        price = order.stop
        break
        price = order.dead
    else:
        requests.post("https://billing.example/exhausted", json=price)
        price = order.final
    requests.post("https://billing.example/after", json=price)
""", {
            "head": (4, {"2.4", "6.12"}),
            "exhausted": (13, {"2.4", "6.12"}),
            "after": (15, {"9.8", "14.8"}),
        }, {
            "base": {"head", "exhausted"}, "next": {"head", "exhausted"},
            "stop": {"after"}, "final": {"after"},
        })

    def test_nested_loop_else_exits_target_outer_loop(self):
        self.check_nested_exits("while order.more:", "while order.inner:")

    def test_nested_for_else_exits_target_outer_loop(self):
        self.check_nested_exits("for item in order.items:", "for part in item.parts:")

    def test_nested_async_for_else_exits_target_outer_loop(self):
        self.check_nested_exits("async for item in order.items:", "async for part in item.parts:")

    def check_nested_exits(self, outer, inner):
        modifier = "async " if outer.startswith("async ") else ""
        self.check_loop_slices(f"""{modifier}def run(order):
    price = order.base
    {outer}
        requests.post("https://billing.example/outer", json=price)
        {inner}
            requests.post("https://billing.example/inner", json=price)
            if order.retry:
                price = order.retry_price
                continue
            price = order.inner_stop
            break
        else:
            if order.done:
                price = order.done_price
                break
            price = order.again
            continue
        requests.post("https://billing.example/tail", json=price)
        break
        requests.post("https://billing.example/dead", json=price)
    else:
        price = order.final
    requests.post("https://billing.example/after", json=price)
""", {
            "outer": (4, {"2.4", "16.12"}),
            "inner": (6, {"2.4", "16.12", "8.16"}),
            "tail": (18, {"10.12"}),
            "after": (23, {"10.12", "14.16", "22.8"}),
        }, {
            "base": {"outer", "inner"}, "again": {"outer", "inner"},
            "retry_price": {"inner"}, "inner_stop": {"tail", "after"},
            "done_price": {"after"}, "final": {"after"},
        })

    def test_for_iterable_read_once_and_target_reset(self):
        self.check_loop_slices("""def run(order):
    price = order.base
    items = order.items
    for price in items:
        requests.post("https://billing.example/head", json=price)
        items = order.other
        price = order.next
    else:
        requests.post("https://billing.example/exhausted", json=price)
    requests.post("https://billing.example/after", json=price)
""", {
            "head": (5, {"4.8"}),
            "exhausted": (9, {"2.4", "7.8"}),
            "after": (10, {"2.4", "7.8"}),
        }, {
            "base": {"exhausted", "after"}, "next": {"exhausted", "after"},
            "items": {"head", "exhausted", "after"}, "other": set(),
        })
        prefix = "value:python:shop/api.py.run:"
        edges = self.backward("head")["evidence"]
        self.assertEqual({e["source"] for e in edges if e["target"] == prefix + "price@4.8"
                          and e["relation"] == "flows_to"}, {prefix + "items@3.4"})

    def test_async_for_target_reset_and_exhaustion(self):
        self.check_loop_slices("""async def run(order):
    price = order.base
    items = order.items
    async for key, [price, *tail] in items:
        await client.post("https://billing.example/head", json=price)
        items = order.other
        price = await update(order.next)
        continue
    else:
        await client.post("https://billing.example/exhausted", json=price)
    await client.post("https://billing.example/after", json=price)
""", {
            "head": (5, {"4.20"}),
            "exhausted": (10, {"2.4", "7.8"}),
            "after": (11, {"2.4", "7.8"}),
        }, {
            "base": {"exhausted", "after"}, "next": {"exhausted", "after"},
            "items": {"head", "exhausted", "after"}, "other": set(),
        })
        prefix = "value:python:shop/api.py.run:"
        edges = graph.run(self.db, "code_slice", node=prefix + "items@3.4",
                          direction="forward")["evidence"]
        self.assertEqual({e["target"] for e in edges if e["line"] == 4
                          and e["relation"] == "flows_to" and e["target"].startswith(prefix)},
                         {prefix + name for name in ("key", "price@4.20", "tail")})

    def test_awaited_iterable_slices(self):
        (self.file.parent / "money.py").write_text("""async def rows(value, *, rate):
    return value, rate
""")
        factory = "python:shop/money.py.rows"
        prefix = "value:python:shop/api.py.run:"
        for modifier, column in (("", 8), ("async ", 14)):
            with self.subTest(modifier=modifier):
                self.file.write_text(f"""from .money import rows as fetch

async def run(price, order):
    {modifier}for price, [price, *tail] in await fetch(price, rate=order.rate):
        await client.post("https://billing.example/body", json=price)
    await client.post("https://billing.example/after", json=price)
    {modifier}for other in await wrap(fetch(price, rate=order.rate)):
        pass
""")
                self.assertEqual(engine.index(self.db, self.root)["errors"], [])
                first = prefix + f"price@4.{column}"
                last = prefix + f"price@4.{column + 8}"
                targets = {first, last, prefix + "tail"}
                forward = graph.run(self.db, "code_slice", node=factory,
                                    direction="forward")["evidence"]
                self.assertEqual({(e["target"], e["line"]) for e in forward
                                  if e["relation"] == "py_result" and e["source"] == factory},
                                 {(target, 4) for target in targets})
                for target in targets | {prefix + "other"}:
                    edges = graph.run(self.db, "code_slice", node=target,
                                      direction="backward")["evidence"]
                    self.assertEqual({e["source"] for e in edges if e["target"] == target
                                      and e["relation"] == "py_result"},
                                     {factory} if target in targets else set())
                for endpoint, line, inputs in (("body", 5, {last}),
                                               ("after", 6, {last, prefix + "price"})):
                    edges = self.backward(endpoint)["evidence"]
                    self.assertEqual({e["source"] for e in edges if e["line"] == line
                                      and e["relation"] == "flows_to"}, inputs)

    def test_awaited_row_slices(self):
        (self.file.parent / "money.py").write_text("async def convert(value): return value\n")
        factory = "python:shop/money.py.convert"
        prefix = "value:python:shop/api.py.run:"
        row = """[
        (await fetch(a), [
            await fetch(b),
            await fetch(c), await fetch(d), e]),
        [a, (b, await fetch(e), d)],
    ]"""
        for named in (False, True):
            with self.subTest(named=named):
                header = "for x, [x, *mid, last] in "
                loop = f"rows = {row}\n    a = e\n    {header}rows" if named else header + row
                self.file.write_text(f"""from .money import convert as fetch

async def run(x, a, b, c, d, e):
    {loop}:
        requests.post("https://billing.example/body", json=x)
""")
                self.assertEqual(engine.index(self.db, self.root)["errors"], [])
                line = 11 if named else 4
                guard = f"condition:python:shop/api.py.run:{line}:true"
                first, last_x = prefix + f"x@{line}.8", prefix + f"x@{line}.12"
                expected = {first: [5], last_x: [6], prefix + "mid": [7, 8], prefix + "last": []}
                edges = graph.run(self.db, "code_slice", node=factory, direction="forward")["evidence"]
                self.assertCountEqual([(e["target"], e["line"]) for e in edges
                                       if e["source"] == factory and e["relation"] == "py_result"],
                                      [(target, n) for target, lines in expected.items() for n in lines])
                for target, lines in expected.items():
                    edges = graph.run(self.db, "code_slice", node=target, direction="backward")["evidence"]
                    self.assertCountEqual([(e["source"], e["line"]) for e in edges
                                           if e["target"] == target and e["relation"] == "py_result"],
                                          [(factory, n) for n in lines])
                    self.assertIn((guard, "controls", target),
                                  {(e["source"], e["relation"], e["target"]) for e in edges})
                    inputs = {e["source"] for e in edges if e["target"] == guard
                              and e["relation"] == "flows_to"}
                    self.assertEqual(inputs, {prefix + n for n in (("rows",) if named else (*"abcde", "fetch"))})
                edges = self.backward("body")["evidence"]
                self.assertEqual({e["source"] for e in edges if e["line"] == (12 if named else 10)
                                  and e["relation"] == "flows_to"}, {last_x})

    def test_shared_row_slices(self):
        (self.file.parent / "money.py").write_text("async def convert(value): return value\n")
        factory = "python:shop/money.py.convert"
        prefix = "value:python:shop/api.py.run:"
        for between in ("pass", "expose(rows)"):
            with self.subTest(between=between):
                self.file.write_text(f"""from .money import convert as fetch

async def run(a, b):
    a = b
    rows = [(fetch(a),
             await fetch(b))]
    a = other
    for x, y in rows: pass
    {between}
    for u, v in rows: pass
""")
                self.assertEqual(engine.index(self.db, self.root)["errors"], [])
                # Check multiplicity before SQLite can collapse identical bindings.
                ports = []
                extractors.python("shop/api.py", self.file.read_text(), ports=ports)
                self.assertCountEqual(
                    [(role, node, line) for _, role, node, line in ports
                     if role in ("py_calls", "py_argument")],
                    [("py_calls", "python:shop/api.py.run", line) for line in (5, 6)]
                    + [("py_argument", prefix + "a@4.4", 5), ("py_argument", prefix + "b", 6)],
                )
                expected = []
                for target, arg, line, header in (("x", "a@4.4", 5, 8), ("y", "b", 6, 8),
                                                   ("u", "a@4.4", 5, 10), ("v", "b", 6, 10)):
                    if header == 10 and between != "pass":
                        expected.append((prefix + "rows", "flows_to", prefix + target, header))
                    else:
                        expected.extend([
                            (factory, "py_result", prefix + target, line),
                            (prefix + arg, "flows_to", prefix + target, header),
                            (prefix + "fetch", "flows_to", prefix + target, header),
                        ])
                targets = {prefix + name for name in "xyuv"}
                for direction, nodes, index in (
                    ("forward", {factory, prefix + "a@4.4", prefix + "b", prefix + "rows"}, 0),
                    ("backward", targets, 2),
                ):
                    for node in nodes:
                        edges = graph.run(self.db, "code_slice", node=node, direction=direction)["evidence"]
                        actual = [(e["source"], e["relation"], e["target"], e["line"]) for e in edges
                                  if e["target"] in targets and e["relation"] in ("flows_to", "py_result")]
                        self.assertCountEqual([e for e in actual if e[index] == node],
                                              [e for e in expected if e[index] == node])

    def test_nested_capture_slices(self):
        for pattern, before, body, between, positional in (
            ("key, part", "pass", "pass", "pass", True),
            ("key, *part", "pass", "pass", "pass", True),
            ("key, part", "pass", "lambda part: part.clear()", "pass", True),
            ("key, part", "pass", "pass", "[part for part in a if part]", True),
            ("key, part", "part = a; use(part)", "pass", "part = b; use(part)", True),
            ("key, part", "pass", "part.clear()", "pass", False),
            ("key, part", "pass", "pass", "alias = part", False),
            ("key, part", "pass", "pass", "locals()['part'].clear()", False),
            ("key, part", "pass", "pass", "expose(part)", False),
            ("key, part", "pass", "pass", "if part: pass", True),
            ("key, part", "pass", "if part and a: pass", "assert not part or b", True),
            ("key, part", "pass", "assert part", "while part: break", True),
            ("key, part", "pass", "assert part", "flag = a if part else b", True),
            ("key, part", "pass", "assert part", "lambda part: expose(part)", True),
            ("key, part", "pass", "assert part", "[expose(part) for part in a]", True),
            ("key, part", "pass", "assert part", "part = b; expose(part)", True),
            ("key, part", "pass", "assert part", "if a: part = b\n    if part: pass", True),
            ("key, part", "pass", "assert part", "if a: part = b\n    expose(part)", False),
            ("key, part", "pass", "assert part", "if part and expose(part): pass", False),
            ("key, part", "pass", "alias = part or a", "if part: pass", False),
            ("key, part", "pass", "assert part", "alias = a and part", False),
            ("key, part", "pass", "assert part", "if bool(part): pass", True),
            ("key, part", "pass", "size = len(part)", "flag = bool(part)", True),
            ("key, part", "len = a", "assert bool(part)", "assert bool(part)", True),
            ("key, part", "len = a", "assert len(part)", "assert bool(part)", False),
            ("key, part", "pass", "assert len(part)", "bool(part); bool = a", False),
            ("key, part", "check = len", "check(part)", "bool(part)", False),
            ("key, part", "pass", "len(part)", "a.bool(part)", False),
            ("key, part", "pass", "len(part, a)", "bool(part)", False),
            ("key, part", "pass", "len(part)", "bool(part, flag=a)", False),
            ("key, part", "pass", "len(*part)", "bool(part)", False),
            ("key, part", "pass", "len(part)", "bool(part or a)", False),
            ("key, part", "pass", "bool(part)", "lambda: len(part)", False),
            ("key, part", "pass", "len(part)", "[bool(part) for bool in a]", False),
            ("key, part", "pass", "len(part)", "if bool(part) and expose(part): pass", False),
            ("key, part", "pass", "if len(part): part.clear()", "bool(part)", False),
            ("key, part", "pass", "assert part", "if part is None: pass", True),
            ("key, part", "pass", "flag = None is part", "assert part is not None", True),
            ("key, part", "pass", "assert None is not part", "part = b; expose(part)", True),
            ("key, part", "pass", "assert part is not None", "expose(part)", False),
            ("key, part", "pass", "pass", "if None is not part and expose(part): pass", False),
            ("key, part", "pass", "pass", "if part is None is a: pass", False),
            ("key, part", "pass", "pass", "if None == part: pass", False),
            ("key, part", "pass", "pass", "if part is a: pass", False),
            ("key, part", "pass", "assert part is not None", "part.clear()", False),
            ("key, part", "pass", "pass", "lambda: part is None", False),
            ("key, part", "pass", "assert part", "lambda: not part", False),
            ("key, part", "pass", "assert part", "if locals(): pass", False),
            ("key, part", "pass", "pass", "lambda part=part: part", False),
            ("key, part", "callback = lambda: part", "pass", "pass", False),
            ("key, part", "pass", "pass", "[part for part in part]", False),
            ("key, part", "pass", "pass", "if a: part = b\n    expose(part)", False),
            ("key, *part", "pass", "pass", "part[0].clear()", False),
        ):
            with self.subTest(pattern=pattern, before=before, body=body, between=between):
                self.file.write_text(f"""def run(a, b):
    {before}
    rows = [(a, [b]), (a, (b,))]
    for {pattern} in rows:
        {body}
    {between}
    for x, [y] in rows: pass
""")
                self.check_named_read(positional, 7 + body.count("\n") + between.count("\n"))

    def test_capture_filter_slices(self):
        size = "[i for i in a if len(part)]"
        flag = "{i for i in b if bool(part)}"

        def check(body, between, positional, setup=""):
            source = f"""def run(a, b):
    rows = [(a, [b])]
    for key, part in rows:
        {body}
    {between}
    for x, [y] in rows: pass
"""
            nested = setup.endswith(":")
            if nested:
                source = textwrap.indent(source, "    ")
            self.file.write_text(setup + "\n" + source)
            self.check_named_read(positional, 7, "outer.run" if nested else "run")

        for body, between, positional in (
            (size, flag, True),
            (flag, "{i: j for i in a if bool(part) for j in b if len(part)}", True),
            ("[len for len in a]", size, True),
            ("[len for len in range(len(part))]", flag, True),
            ("[part for part in a if expose(part)]", flag, True),
            ("[part for part in expose(part) if len(part)]", flag, False),
            ("[i for i in a if len(part) for j, len in b]", flag, False),
            (size, "{i: j for bool in a for i, j in b if bool(part)}", False),
            (size, "[i for bool in a if [i for i in b if bool(part)]]", False),
            (size, "{i for i in b if bool(part) and expose(part)}", False),
            ("[part.clear() for i in a if len(part)]", flag, False),
            (size, "[part for i in a if bool(part)]", False),
            ("[i for i in a if len(part, b)]", flag, False),
            (size, "[i for i in b if bool(*part)]", False),
            (size, "[i for i in b if bool(part, flag=a)]", False),
            ("[len(part) for i in a]", flag, True),
            ("{bool(part) for i in a}", "[bool(part) for j in b]", True),
            ("{len(part) for i in a}", "{len(part): bool(part) for j in b}", True),
            ("{bool(part): len(part) for i in a}", flag, True),
            ("[len(part) for i in a for j, len in b]", flag, False),
            (size, "{bool(part): i for bool, i in b}", False),
            (size, "{i: len(part) for i in a for len in b}", False),
            (size, "[[bool(part) for j in b] for bool in a]", False),
            (size, "{len(part): expose(part) for i in b}", False),
            ("[(bool(part), part.clear()) for i in a]", flag, False),
            (size, "[len(*part) for i in b]", False),
            (size, "{bool(part, flag=a) for i in b}", False),
            (size, "[lambda: len(part) for i in b]", False),
            (size, "[j for i in a for j in [len(part) for k in b]]", True),
            (size, "[j for i in a for j in [k for k in b if bool(part)]]", True),
            (size, "[j for i in a for j in range(len(part))]", True),
            ("{j for i in a for j in (bool(part),)}", flag, True),
            (size, "{i: j for i in a for j in range(len(part))}", True),
            (size, "[j for i in a for j in [len for len in range(len(part))]]", True),
            (size, "[j for len in a for j in [k for k in range(len(part))]]", False),
            (size, "{j for i in a for j in (bool(part),) for bool in b}", False),
            (size, "{i: j for i in a for j in range(len(part)) for k, len in b}", False),
            (size, "[j for i in a for j in (len(part), expose(part))]", False),
            (size, "{j for i in a for j in (bool(part), part.clear())}", False),
            (size, "[j for i in a for j in (len(part), bool(*part))]", False),
            (size, "[j for i in a for j in (len(part), lambda: bool(part))]", False),
            (size, "[lambda: bool(part) for i in b if bool(part)]", False),
            (size, "bool = a; " + flag, False),
        ):
            with self.subTest(body=body, between=between):
                check(body, between, positional)

        for setup, positional in (("len = custom", False), ("def outer(bool):", False),
                                  ("def outer(other):", True)):
            with self.subTest(setup=setup):
                check(size, flag, positional, setup)
                check("[j for i in a for j in range(len(part))]",
                      "{j for i in b for j in (bool(part),)}", positional, setup)
                check("[len(part) for i in a]", "{j: bool(part) for j in b}", positional, setup)

    def test_mixed_async_capture_slices(self):
        inside = "[bool(part) async for i in stream if len(part) for j in (bool(part),)]"
        between = "{len(part): bool(part) for i in items async for j in scan(len(part)) if bool(part)}"
        self.check_nested_guards(inside, between, {
            4: ("stream", "len", "bool"),
            5: ("items", "scan", "len", "bool"),
        }, asynchronous=True)

        for body, after, positional in (
            ("{len(part) for i in items async for j in stream if bool(part)}", inside, True),
            ("[len async for len in scan(len(part)) for j in items]",
             "[bool for bool in (bool(part),) async for j in stream]", True),
            ("[part async for part in stream for j in items if expose(part)]", between, True),
            ("[part async for part in scan(part) for j in items]", between, False),
            (inside.replace("for j in", "for len in"), between, False),
            ("[bool(part) async for bool in stream for j in items]", between, False),
            (inside, "{j for len in items async for j in scan(len(part))}", False),
            (inside, "{i: bool(part) for i in items async for bool in stream}", False),
            ("[j async for i in stream for j in await load(len(part))]",
             "{await check(bool(part)) for i in items async for j in stream}", True),
            ("[part.clear() async for i in stream for j in items if len(part)]", between, False),
            (inside, "{j for i in items async for j in scan(bool(part), part)}", False),
            (inside, "[lambda: len(part) async for i in stream for j in items]", False),
        ):
            with self.subTest(body=body, after=after):
                self.file.write_text(f"""async def run(a, b):
    rows = [(a, [b])]
    for key, part in rows:
        {body}
    {after}
    for x, [y] in rows: pass
""")
                self.check_named_read(True, 3, targets=("key", "part"))
                self.check_named_read(positional, 6)

    def test_nested_async_capture_first_iterable(self):
        inside = "[[len async for len in scan(len(part))] async for i in stream]"
        between = "[[bool async for bool in scan(bool(part))] async for j in stream]"
        for shadow in (None, "len", "bool"):
            with self.subTest(shadow=shadow):
                body = inside.replace("for i in", "for len in") if shadow == "len" else inside
                after = between.replace("for j in", "for bool in") if shadow == "bool" else between
                self.check_nested_guards(body, after, {
                    4: ("stream", "scan") if shadow == "len" else ("stream", "scan", "len"),
                    5: ("stream", "scan") if shadow == "bool" else ("stream", "scan", "bool"),
                }, asynchronous=True, positional=shadow is None)
                self.check_named_read(True, 3, targets=("key", "part"))

    def test_nested_filter_later_async_target(self):
        def guard(name, target):
            return (f"[j for i in items if [{name} async for {name} in scan({name}(part))] "
                    f"async for j, {target} in stream]")

        reads = ("items", "scan", "stream")
        for shadow in (None, "len", "bool"):
            with self.subTest(shadow=shadow):
                inside = guard("len", "len" if shadow == "len" else "tag")
                between = guard("bool", "bool" if shadow == "bool" else "tag")
                self.check_nested_guards(inside, between, {
                    4: reads if shadow == "len" else (*reads, "len"),
                    5: reads if shadow == "bool" else (*reads, "bool"),
                }, asynchronous=True, positional=shadow is None)
                self.check_named_read(True, 3, targets=("key", "part"))

    def test_nested_outer_first_iterable_later_async_target(self):
        (self.file.parent / "money.py").write_text("async def convert(value): return value\n")
        factory = "python:shop/money.py.convert"
        prefix = "value:python:shop/api.py.run:"
        for name in ("len", "bool"):
            inner = f"[{name} async for {name} in scan({name}(part))]"
            for iterable, reads, positional in (
                (inner, ("scan", name, "stream"), True),
                (f"items if {inner}", ("items", "scan", "stream"), False),
            ):
                with self.subTest(name=name, iterable=iterable):
                    guard = f"[j for i in {iterable} async for j, {name} in stream]"
                    self.check_nested_guards(guard, guard, {4: reads, 5: reads},
                                             asynchronous=True, positional=positional)
                    self.check_named_read(True, 3, targets=("key", "part"))

                    builtin = prefix + name
                    edges = graph.run(self.db, "code_slice", node=builtin, direction="forward")["evidence"]
                    self.assertCountEqual(
                        [(e["target"], e["line"]) for e in edges
                         if e["source"] == builtin and e["relation"] == "flows_to"],
                        [(f"condition:python:shop/api.py.run:{line}:true", line)
                         for line in (4, 5)] if positional else [],
                    )

                    self.file.write_text(f"""from .money import convert as fetch

async def run(a, b):
    rows = [(await fetch(a),
             [await fetch(b)])]
    for key, part in rows:
        if {guard}: pass
    for x, [y] in rows: pass
""")
                    self.assertEqual(engine.index(self.db, self.root)["errors"], [])
                    results = [(prefix + "key", 4)]
                    if positional:
                        results.extend([(prefix + "x", 4), (prefix + "y", 5)])
                    edges = graph.run(self.db, "code_slice", node=factory, direction="forward")["evidence"]
                    self.assertCountEqual([(e["target"], e["line"]) for e in edges
                                           if e["source"] == factory and e["relation"] == "py_result"],
                                          results)
                    for target in ("key", "part", "x", "y"):
                        node = prefix + target
                        edges = graph.run(self.db, "code_slice", node=node, direction="backward")["evidence"]
                        self.assertCountEqual([(e["source"], e["line"]) for e in edges
                                               if e["target"] == node and e["relation"] == "py_result"],
                                              [(factory, line) for dst, line in results if dst == node])

    def test_mixed_async_generator_capture_fallback(self):
        self.file.write_text("""async def run(a, b):
    rows = [(a, [b])]
    for key, part in rows: pass
    deferred = (bool(part) for i in items async for j in stream)
    for x, [y] in rows: pass
""")
        self.check_named_read(False, 3, targets=("key", "part"))
        self.check_named_read(False, 5)

    def test_nested_capture_guard_evidence(self):
        self.check_nested_guards("part", "not part")

    def test_nested_builtin_guard_evidence(self):
        self.check_nested_guards("len(part)", "bool(part)", {4: ("len",), 5: ("bool",)})
        self.check_nested_guards("bool(part)", "len(part)", {4: ("bool",), 5: ("len",)})

    def test_nested_identity_guard_evidence(self):
        self.check_nested_guards("part is None", "None is not part")

    def check_nested_guards(self, inside, between, extra_reads=None, *, asynchronous=False,
                            positional=True):
        header = "async def" if asynchronous else "def"
        self.file.write_text(f"""{header} run(a, b):
    rows = [(a, [b])]
    for key, part in rows:
        if {inside}: pass
    if {between}: pass
    for x, [y] in rows: pass
""")
        self.check_named_read(positional, 6)
        prefix = "value:python:shop/api.py.run:"
        for name, line in (("part", 4), ("part", 5), ("rows", 6)):
            source = prefix + name
            guard = f"condition:python:shop/api.py.run:{line}:true"
            for direction, node in (("forward", source), ("backward", guard)):
                edges = graph.run(self.db, "code_slice", node=node, direction=direction)["evidence"]
                expected = {(source, line)}
                if direction == "backward" and extra_reads:
                    expected.update((prefix + read, line) for read in extra_reads.get(line, ()))
                self.assertEqual({
                    (e["source"], e["line"]) for e in edges
                    if e["relation"] == "flows_to" and e["target"] == guard
                }, expected)

    def test_unsafe_prior_iteration(self):
        for header, body in (("x, [y]", "rows.clear()"), ("x, [y]", "alias = rows"),
                             ("x, [y]", "rows = other"), ("rows, [y]", "pass"),
                             ("x, y", "y.clear()"), ("x, y, z", "pass"),
                             ("row", "expose(row)")):
            source = f"""def run(a, b):
    rows = [(a, [b])]
    for {header} in rows: {body}
    for u, [v] in rows: pass
"""
            prefix = "value:python:api.py.run:"
            inputs = [(src.split("@")[0], dst) for src, rel, dst, _ in extractors.python("api.py", source)
                      if rel == "flows_to" and dst in (prefix + "u", prefix + "v")]
            self.assertEqual(set(inputs), {(prefix + "rows", prefix + n) for n in "uv"}, (header, body))

    def test_awaited_row_exclusions(self):
        (self.file.parent / "money.py").write_text("async def convert(value): return value\n")
        self.file.write_text("""from .money import convert as fetch

async def run(a, extra):
    for b, c in [(wrap(await fetch(a)), await wrap(fetch(a)))]: pass
    for d, e in [(await fetch(a), a), (a,)]: pass
    for f, g in [(await fetch(a), *extra)]: pass
    for h, i in [(await fetch(a), a), *extra]: pass
    rows = [(await fetch(a), a)]
    expose(rows)
    for j, k in rows: pass
    async for m, n in [(await fetch(a), a)]: pass
""")
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        factory = "python:shop/money.py.convert"
        edges = graph.run(self.db, "code_slice", node=factory, direction="forward")["evidence"]
        self.assertFalse([e for e in edges if e["relation"] == "py_result"])
        self.assertEqual({line for line, in self.db.execute(
            "SELECT line FROM bindings WHERE role='py_argument'"
        )}, {4, 5, 6, 7, 8, 11})
        for name in "bcdefghijkmn":
            edges = graph.run(self.db, "code_slice", node="value:python:shop/api.py.run:" + name,
                              direction="backward")["evidence"]
            self.assertFalse([e for e in edges if e["relation"] == "py_result"], name)

    def test_literal_unpack_data_and_shared_guard(self):
        self.file.write_text("""def rate():
    return 1

def run(x, a, b, c, d, e, f):
    for x, [x, *mid, last] in [(a, [x, rate(), b, c]), [d, (e, f)]]:
        requests.post("https://billing.example/head", json=x)
        x = last
    return x
""")
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        prefix = "value:python:shop/api.py.run:"
        guard = "condition:python:shop/api.py.run:5:true"
        rate = "python:shop/api.py.rate"
        expected = {
            "x@5.8": {"a", "d"}, "x@5.12": {"x", "e"},
            "mid": {"b"}, "last": {"c", "f"},
        }
        for name, fields in expected.items():
            target = prefix + name
            edges = graph.run(self.db, "code_slice", node=target, direction="backward")["evidence"]
            direct = {(prefix + field, "flows_to") for field in fields}
            direct.add((guard, "controls"))
            if name == "mid":
                direct.add((rate, "returns_to"))
            self.assertEqual({(e["source"], e["relation"]) for e in edges
                              if e["target"] == target}, direct)
        for start, relation, name in ((rate, "returns_to", "mid"), (prefix + "a", "flows_to", "x@5.8"),
                                      (prefix + "x", "flows_to", "x@5.12")):
            edges = graph.run(self.db, "code_slice", node=start, direction="forward")["evidence"]
            self.assertEqual({e["target"] for e in edges if e["source"] == start
                              and e["relation"] == relation and e["line"] == 5}, {guard, prefix + name})
        edges = self.backward("head")["evidence"]
        self.assertEqual({e["source"] for e in edges if e["line"] == 6 and e["relation"] == "flows_to"},
                         {prefix + "x@5.12"})
        edges = graph.run(self.db, "code_slice", node="python:shop/api.py.run",
                          direction="backward")["evidence"]
        self.assertEqual({e["source"] for e in edges if e["line"] == 8},
                         {prefix + "x", prefix + "x@7.8"})

    def test_literal_unpack_fallback_and_empty_capture(self):
        for row in ("unknown", "(c,)", "(c, d, e)", "(c, *rest)", "(c, unknown)"):
            source = f"def run():\n    for x, [y, *z] in [(a, [b]), {row}]: pass"
            edges = extractors.python("api.py", source)
            for field in ("a", "b"):
                self.assertEqual({dst.split(":")[-1] for src, rel, dst, _ in edges
                                  if src.endswith(":" + field) and rel == "flows_to"
                                  and dst.startswith("value:")}, {"x", "y", "z"}, row)
        edges = extractors.python("api.py", "def run():\n    for x, *y, z in [(a,b)]: pass")
        self.assertEqual([rel for _, rel, dst, _ in edges if dst.endswith(":y")], ["controls"])

    def test_named_literal_versions(self):
        self.file.write_text("""def rate():
    return 1

def run(a, b, flag):
    a = b
    rows: tuple = ((b, [a, rate(), b]),)
    if rows and flag and len(rows):
        a = rate()
    for x, [x, *mid, last] in rows:
        requests.post("https://billing.example/head", json=x)
""")
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        prefix = "value:python:shop/api.py.run:"
        guard = "condition:python:shop/api.py.run:9:true"
        rate = "python:shop/api.py.rate"
        for name, source in (("x@9.8", prefix + "b"), ("x@9.12", prefix + "a@5.4"),
                             ("mid", rate), ("last", prefix + "b"), ("guard", prefix + "rows")):
            target = guard if name == "guard" else prefix + name
            relation = "returns_to" if source == rate else "flows_to"
            edges = graph.run(self.db, "code_slice", node=target, direction="backward")["evidence"]
            expected = {(source, relation)}
            if target != guard:
                expected.add((guard, "controls"))
            self.assertEqual({(e["source"], e["relation"]) for e in edges
                              if e["target"] == target}, expected)
            edges = graph.run(self.db, "code_slice", node=source, direction="forward")["evidence"]
            self.assertIn((target, relation, 9), {(e["target"], e["relation"], e["line"])
                                                  for e in edges if e["source"] == source})
        self.assertEqual({e["source"] for e in self.backward("head")["evidence"]
                          if e["line"] == 10 and e["relation"] == "flows_to"}, {prefix + "x@9.12"})

    def test_named_literal_read_slices(self):
        for read, positional in (
            ("[rows.value for rows in a if rows]", True),
            ("{item for item in b if a}", True),
            ("{k: rows for k, rows in a if b}", True),
            ("[rows for rows in rows]", False),
            ("[v for v in a if expose(rows)]", False),
            ("{k: rows for k in a}", False),
            ("[rows.clear() for v in b]", False),
            ("[len(rows) for len in a]", False),
            ("[v for bool, v in b if bool(rows)]", False),
            ("(v for v in a)", False),
            ("[v for obj.v in a]", False),
            ("callback = lambda: a", True),
            ("callback = lambda rows: rows", True),
            ("(lambda len: len(b))(mutate)", True),
            ("callback = lambda: rows", False),
            ("callback = lambda rows=rows: rows", False),
            ("callback = lambda: rows.clear()", False),
            ("(lambda bool: bool(rows))(mutate)", False),
            ("if len(rows): callback = lambda: expose(rows)", False),
            ("if bool(rows): (lambda item: item)(rows)", False),
            ("callback = lambda: [v for v in a]", False),
            ("callback = lambda: (v := a)", False),
            ("if rows: pass", True),
            ("if not rows: pass", True),
            ("present = rows is not None", True),
            ("assert None is not rows", True),
            ("if rows and not (rows is None): pass", True),
            ("if rows and expose(rows): pass", False),
            ("if rows is not None: alias = rows", False),
            ("if not rows or rows.pop(): pass", False),
            ("if rows: expose(rows[0])", False),
            ("alias = rows is not None and rows", False),
            ("if a: expose(rows); present = not rows", False),
            ("if None is not rows == b: pass", False),
            ("if bool(rows): pass", True),
            ("present = bool(rows)", True),
            ("if bool(rows) and len(rows): pass", True),
            ("if bool(rows) and expose(rows): pass", False),
            ("if rows.pop() or bool(rows): pass", False),
            ("alias = bool(rows) and rows", False),
            ("if builtins.bool(rows): pass", False),
            ("truth = bool; truth(rows)", False),
            ("if bool(*rows): pass", False),
            ("if bool(x=rows): pass", False),
            ("if bool(rows, a): pass", False),
            ("if bool(rows, extra=a): pass", False),
            ("if bool(rows[0]): pass", False),
            ("if len(rows): pass", True),
            ("assert len(rows) > 0", True),
            ("if len(rows) and expose(rows): pass", False),
            ("if rows.pop() or len(rows): pass", False),
            ("if len(rows) and rows: alias = rows", False),
            ("if obj.len(rows): pass", False),
            ("if size(rows): pass", False),
            ("if len(*rows): pass", False),
            ("if len(obj=rows): pass", False),
            ("if len(rows, a): pass", False),
            ("if len(rows, extra=a): pass", False),
            ("if len(rows[0]): pass", False),
        ):
            for inside in (False, True):
                with self.subTest(read=read, inside=inside):
                    self.file.write_text(f"""def run(a, b):
    rows = [(a, b)]
    {"pass" if inside else read}
    for x, y in rows:
        {read if inside else "pass"}
""")
                    self.check_named_read(positional, 4)

    def test_comprehension_scope_edges(self):
        edges = extractors.python("api.py", """def send(value): return value
def run(items, flag, extra):
    items = source
    result = {send: send(items.field) for send, items in items if flag}
    keep = [send(item, extra) for item in items if flag]
    return [send(item) for send, item in items if flag]
""")
        caller = "python:api.py.run"
        callee = "python:api.py.send"
        prefix = "value:" + caller + ":"
        for line, target in ((4, prefix + "result"), (5, prefix + "keep"), (6, caller)):
            expected = {prefix + "items@3.4", prefix + "flag"}
            if line == 5:
                expected.add(prefix + "extra")
            self.assertEqual({src for src, rel, dst, loc in edges
                              if loc == line and dst == target and rel == "flows_to"}, expected)
        self.assertCountEqual([edge for edge in edges if edge[3] >= 4 and
                               edge[1] in ("calls", "returns_to", "call_flows_to")],
                              [(caller, "calls", callee, 5),
                               (callee, "returns_to", prefix + "keep", 5),
                               (prefix + "extra", "call_flows_to", callee, 5)])

    def test_lambda_receiver_integrations(self):
        source = """def send(value): pass
def run(client, bus, url):
    (lambda client: client.get("https://billing.example/check"))(client)
    (lambda bus: bus.publish("orders.created", url))(bus)
    (lambda cache: cache.get("https://ignored.example"))(client)
    result = (lambda send: send(url))(bus)
def listen(bus):
    (lambda bus: bus.subscribe("orders.created"))(bus)
"""
        def integrations():
            engine.index(self.db, self.root)
            return self.db.execute(
                "SELECT rel, dst, line FROM edges WHERE rel IN "
                "('calls_get', 'publishes', 'consumes', 'calls', 'returns_to') ORDER BY line"
            ).fetchall()

        self.file.write_text(source)
        messages = [("publishes", "topic:orders.created", 4), ("consumes", "topic:orders.created", 8)]
        self.assertEqual(integrations(), [("calls_get", "url:https://billing.example/check", 3), *messages])
        self.assertIn(3, [e["line"] for e in self.backward("check")["evidence"]])
        self.assertIn("listen", str(engine.query(self.db, "orders.created")))
        self.file.write_text(source.replace('"https://billing.example/check"', "url"))
        self.assertEqual(integrations(), [("calls_get", "unresolved:python:shop/api.py.run:3", 3), *messages])

    def test_lambda_shadowing_after_try(self):
        self.file.write_text("""def send(value): return value
def run(bus, url):
    try:
        pass
    finally:
        pass
    indirect = (lambda send: send(url))(bus)
    direct = send(url)
""")
        engine.index(self.db, self.root)
        edges = self.db.execute(
            "SELECT rel, dst, line FROM edges WHERE rel IN ('calls', 'returns_to') ORDER BY rel"
        ).fetchall()
        self.assertEqual(edges, [
            ("calls", "python:shop/api.py.send", 8),
            ("returns_to", "value:python:shop/api.py.run:direct", 8),
        ])

    def test_lambda_parameter_scope(self):
        self.file.write_text("""def run(a, b):
    rows = [(a, b)]
    a = b
    callback = lambda a=a, *, rows=None: (a, rows.value)
    for x, y in rows: pass
""")
        self.check_named_read(True, 5)
        prefix = "value:python:shop/api.py.run:"
        edges = graph.run(self.db, "code_slice", node=prefix + "callback",
                          direction="backward")["evidence"]
        self.assertEqual([e["source"] for e in edges if e["target"] == prefix + "callback"],
                         [prefix + "a@3.4"])

    def test_only_body_lambdas_capture_function_writes(self):
        self.file.write_text("""def send(value): return value
@decorate(lambda: send(a))
def run(a, secret, cb=lambda: send(a)):
    callback = lambda: send(a)
    a = secret
""")
        engine.index(self.db, self.root)
        lines = self.db.execute(
            "SELECT line FROM edges WHERE rel='call_flows_to' AND src=? AND dst=?",
            ("value:python:shop/api.py.run:a@5.4", "python:shop/api.py.send"),
        ).fetchall()
        self.assertEqual(lines, [(4,)])

    def test_early_lambda_capture(self):
        self.file.write_text("""def run(a, b):
    mutate = lambda: rows.clear()
    rows = [(a, b)]
    mutate()
    for x, y in rows: pass
""")
        self.check_named_read(False, 5)

    def test_named_literal_builtin_scope(self):
        for builtin, other in (("len", "bool"), ("bool", "len")):
            with self.subTest(builtin=builtin):
                self.check_builtin_scope(builtin, other)

    def check_builtin_scope(self, builtin, other):
        for setup, positional in (
            (f"def unrelated({builtin}): pass", True),
            ("def invalid(): nonlocal missing", False),
            ("import helpers\ndef invalid(): nonlocal missing", False),
            ("import helpers", True),
            (f"{other} = custom", True),
            (f"def outer({other}):", True),
            (f"def {builtin}(value): return value", False),
            (f"{builtin} = custom", False),
            (f"from helpers import size as {builtin}", False),
            (f"import helpers as {builtin}", False),
            ("from helpers import *", False),
            (f"def outer({builtin}):", False),
            ("def outer(other):", True),
        ):
            with self.subTest(setup=setup):
                nested = setup.endswith(":")
                body = f"""def run(a, b):
    rows = [(a, b)]
    if {builtin}(rows): pass
    for x, y in rows:
        assert {builtin}(rows)
"""
                if nested:
                    body = textwrap.indent(body, "    ")
                self.file.write_text(setup + "\n" + body)
                self.check_named_read(positional, 5 + setup.count("\n"),
                                      "outer.run" if nested else "run")

        self.file.write_text(f"""def run(a, b, {other}):
    rows = [(a, b)]
    if {builtin}(rows): pass
    for x, y in rows:
        assert {builtin}(rows)
""")
        self.check_named_read(True, 4)

        for params, before, after in (
            (f"a, b, {builtin}", "pass", "pass"),
            ("a, b", f"{builtin} = custom", "pass"),
            ("a, b", "pass", f"{builtin} = custom"),
            ("a, b", f"for {builtin} in items: pass", "pass"),
            ("a, b", f"from helpers import {builtin}", "pass"),
        ):
            with self.subTest(params=params, before=before, after=after):
                self.file.write_text(f"""def run({params}):
    rows = [(a, b)]
    {before}
    if {builtin}(rows): pass
    for x, y in rows:
        assert {builtin}(rows)
    {after}
""")
                self.check_named_read(False, 5)

        self.file.write_text(f"""def run(a, b):
    rows = [(a, b)]
    for x, {builtin} in rows:
        if {builtin}(rows): pass
""")
        self.check_named_read(False, 3, targets=("x", builtin))

    def check_named_read(self, positional, line, scope="run", targets=("x", "y")):
        prefix = f"value:python:shop/api.py.{scope}:"
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        inputs = ("a", "b") if positional else ("rows", "rows")
        expected = {(prefix + src, prefix + dst)
                    for src, dst in zip(inputs, targets)}
        for direction, names in (("forward", ("a", "b", "rows")), ("backward", targets)):
            for name in names:
                node = prefix + name
                edges = graph.run(self.db, "code_slice", node=node,
                                  direction=direction)["evidence"]
                direct = {(e["source"], e["target"]) for e in edges
                          if e["relation"] == "flows_to" and e["line"] == line
                          and e["target"] in {prefix + name for name in targets}}
                self.assertEqual({pair for pair in direct if node in pair},
                                 {pair for pair in expected if node in pair})

    def test_named_literal_fallback(self):
        for setup in ("if flag: rows = [(a,b)]", "rows = [(a,b)]\n    if flag: rows = [(b,a)]",
                      "rows = [(a,b), (c,)]", "rows = [(a,b), unknown]", "rows = dynamic()",
                      "rows = [(a,b)]\n    rows.reverse()", "rows = [(a,b)]\n    alias = rows",
                      "rows = [(a,b)]\n    if flag: expose(rows)"):
            edges = extractors.python("api.py", f"def run():\n    {setup}\n    for x, y in rows: pass")
            for name in ("x", "y"):
                inputs = {src.split(":")[-1].split("@")[0] for src, rel, dst, _ in edges
                          if dst.endswith(":" + name) and rel == "flows_to"}
                self.assertEqual(inputs, {"rows"}, setup)

    def test_named_literal_body_mutation_and_overwrite(self):
        source = """def run(rows, flag):
    if flag:
        expose(rows)
    rows = [(a, b)]
    for x, y in rows:
        {}
"""
        for body, expected in (("rows.append((b, a))", {"rows"}), ("rows = other", {"a"})):
            edges = extractors.python("api.py", source.format(body))
            self.assertEqual({src.split(":")[-1].split("@")[0] for src, rel, dst, _ in edges
                              if dst.endswith(":x") and rel == "flows_to"}, expected)

    def test_wide_literal_unpack(self):
        width = 256
        targets = ", ".join(f"t{i}" for i in range(width))
        rows = ", ".join("(" + ", ".join(f"{r}{i}" for i in range(width)) + ")" for r in "ab")
        edges = extractors.python("api.py", f"def run():\n    for {targets} in [{rows}]: pass")
        prefix = "value:python:api.py.run:"
        self.assertCountEqual([(src, dst) for src, rel, dst, _ in edges
                               if rel == "flows_to" and dst.startswith(prefix)],
                              [(prefix + f"{r}{i}", prefix + f"t{i}") for i in range(width) for r in "ab"])

        source = f"""def run():
    rows = [{rows}]
    [rows for rows in unrelated if rows]
    if rows: pass
    if not rows: pass
    if len(rows): pass
    if bool(rows): pass
    for {targets} in rows:
        if rows is not None: pass
        assert len(rows) == 2
        assert bool(rows)
"""
        self.assertCountEqual([(src, dst) for src, rel, dst, _ in extractors.python("api.py", source)
                               if rel == "flows_to" and dst.startswith(prefix + "t")],
                              [(prefix + f"{r}{i}", prefix + f"t{i}") for i in range(width) for r in "ab"])

        second = ", ".join(f"u{i}" for i in range(width))
        shared = source + f"    for {second} in rows: pass\n"
        self.assertCountEqual(
            [(src, dst) for src, rel, dst, _ in extractors.python("api.py", shared)
             if rel == "flows_to" and dst.startswith((prefix + "t", prefix + "u"))],
            [(prefix + f"{r}{i}", prefix + f"{t}{i}") for t in "tu" for i in range(width) for r in "ab"],
        )

        nested = ", ".join("(" + ", ".join(f"[{r}{i}]" for i in range(width)) + ")"
                           for r in "ab")
        unpack = ", ".join(f"[u{i}]" for i in range(width))
        captured = f"""def run():
    rows = [{nested}]
    for {targets} in rows:
        if {" and ".join(f"t{i}" for i in range(width))}: pass
        if {" and ".join(f"len(t{i})" for i in range(width))}: pass
        {{item for item in items if {" and ".join(f"len(t{i})" for i in range(width))}}}
    if {" and ".join(f"bool(t{i})" for i in range(width))}: pass
    [item for item in items if {" and ".join(f"bool(t{i})" for i in range(width))}]
    [({", ".join(f"len(t{i}), bool(t{i})" for i in range(width))}) for item in items]
    [j for item in items for j in ({", ".join(f"len(t{i}), bool(t{i})" for i in range(width))})]
    for {unpack} in rows: pass
"""
        reads = ", ".join(f"len(t{i}), bool(t{i})" for i in range(width))
        filters = " and ".join(f"len(t{i}) and bool(t{i})" for i in range(width))
        mixed = f"""async def run():
    rows = [{nested}]
    for {targets} in rows:
        [({reads}) async for item in stream if {filters} for j in ({reads})]
    [({reads}) for item in items async for j in scan(({reads})) if {filters}]
    for {unpack} in rows: pass
"""
        nested_async = f"""async def run():
    rows = [{nested}]
    for {targets} in rows: pass
    [[(len, bool) async for len, bool in scan(({reads}))] async for item in stream]
    for {unpack} in rows: pass
"""
        nested_filter = f"""async def run():
    rows = [{nested}]
    for {targets} in rows: pass
    [j for i in items if [(len, bool) async for len, bool in scan(({reads}))]
     async for j, tag in stream]
    for {unpack} in rows: pass
"""
        nested_first = f"""async def run():
    rows = [{nested}]
    for {targets} in rows: pass
    [j for i in [(len, bool) async for len, bool in scan(({reads}))]
     async for j, len, bool in stream]
    for {unpack} in rows: pass
"""
        for code, second_line in ((captured, 11), (mixed, 6), (nested_async, 5),
                                  (nested_filter, 6), (nested_first, 6)):
            with self.subTest(second_line=second_line):
                self.assertCountEqual(
                    [(src, dst, line) for src, rel, dst, line in extractors.python("api.py", code)
                     if rel == "flows_to" and dst.startswith((prefix + "t", prefix + "u"))],
                    [(prefix + f"{r}{i}", prefix + f"{t}{i}", line)
                     for t, line in (("t", 3), ("u", second_line)) for i in range(width) for r in "ab"],
                )

    def test_unpack_guard_and_last_write(self):
        self.check_loop_slices("""def run(order, price):
    rows = order.items
    for price, [price, *rest] in rows:
        requests.post("https://billing.example/head", json=price)
        rows = order.other
        if order.retry:
            price = order.next
            continue
            requests.post("https://billing.example/dead", json=price)
        break
    else:
        requests.post("https://billing.example/exhausted", json=price)
    requests.post("https://billing.example/after", json=price)
""", {"head": (4, {"3.16"})}, {
            "items": {"head", "exhausted", "after"}, "other": set(),
            "next": {"exhausted", "after"},
        })
        prefix = "value:python:shop/api.py.run:"
        guard = "condition:python:shop/api.py.run:3:true"
        rows = prefix + "rows@2.4"
        targets = {prefix + name for name in ("price@3.8", "price@3.16", "rest")}
        for start, relation in ((rows, "flows_to"), (guard, "controls")):
            edges = graph.run(self.db, "code_slice", node=start, direction="forward")["evidence"]
            self.assertEqual({e["target"] for e in edges if e["source"] == start
                              and e["line"] == 3 and e["target"].startswith(prefix)
                              and e["relation"] == relation}, targets)
        for target in targets:
            edges = graph.run(self.db, "code_slice", node=target, direction="backward")["evidence"]
            self.assertEqual({(e["source"], e["relation"], e["line"]) for e in edges
                              if e["target"] == target}, {(rows, "flows_to", 3), (guard, "controls", 3)})
        for endpoint, line, names in (("exhausted", 12, {"price", "price@7.12"}),
                                      ("after", 13, {"price", "price@7.12", "price@3.16"})):
            edges = self.backward(endpoint)["evidence"]
            self.assertEqual({e["source"] for e in edges if e["line"] == line
                              and e["relation"] == "flows_to"}, {prefix + n for n in names})

    def test_for_terminal_paths(self):
        self.check_for_terminal_paths("")

    def test_async_for_terminal_paths(self):
        self.check_for_terminal_paths("async ")

    def check_for_terminal_paths(self, modifier):
        self.check_loop_slices(f"""{modifier}def run(order):
    price = order.base
    {modifier}for price in order.items:
        if price:
            return price
        raise ValueError(price)
        requests.post("https://billing.example/dead", json=price)
    requests.post("https://billing.example/after", json=price)
""", {"after": (8, {"2.4"})}, {"base": {"after"}, "items": set()})

    def test_unsupported_loop_falls_back(self):
        self.file.write_text("""def run(order):
    price = order.base
    while order.more:
        price = order.next
        price += 1
    requests.post("https://billing.example/all", json=price)
""")
        engine.index(self.db, self.root)
        edges = self.backward("all")["evidence"]
        self.assertEqual({e["line"] for e in edges}, {2, 3, 4, 6})
        self.assertNotIn("price@", str(edges))

    def test_local_call_inputs_reach_effects_but_return_inputs_do_not(self):
        self.file.write_text("""def send(payload, receipt):
    requests.post("https://billing.example/send")
    if receipt:
        return receipt

def run(enabled, data):
    if enabled:
        send(data, None)
""")
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        prefix = "value:python:shop/api.py."
        url = "url:https://billing.example/send"
        backward = self.backward("send")["evidence"]
        for name in ("run:enabled", "run:data", "send:receipt"):
            with self.subTest(name=name):
                node = prefix + name
                forward = graph.run(self.db, "code_slice", node=node, direction="forward")["evidence"]
                expected = name.startswith("run:")
                self.assertEqual(node in {e["source"] for e in backward}, expected)
                self.assertEqual(url in {e["target"] for e in forward}, expected)
        self.assertNotIn(3, {e["line"] for e in backward})
        self.assertNotIn(4, {e["line"] for e in backward})

    def test_guarded_zero_argument_call_and_nested_result(self):
        self.file.write_text("""def prepare(token):
    requests.post("https://billing.example/audit")
    return token

def send(payload):
    requests.post("https://billing.example/send")

def dispatch():
    send(prepare("sample"))

def run(enabled):
    if enabled:
        dispatch()
""")
        self.assertEqual(engine.index(self.db, self.root)["errors"], [])
        scope = "python:shop/api.py."
        backward = self.backward("send")["evidence"]
        self.assertIn(("controls", scope + "dispatch", 13),
                      {(e["relation"], e["target"], e["line"]) for e in backward})
        self.assertIn(("returns_to", scope + "send", 9),
                      {(e["relation"], e["target"], e["line"]) for e in backward})
        for name in ("run:enabled", "prepare:token"):
            node = "value:" + scope + name
            self.assertIn(node, {e["source"] for e in backward})
            forward = graph.run(self.db, "code_slice", node=node, direction="forward")["evidence"]
            targets = {e["target"] for e in forward}
            self.assertIn("url:https://billing.example/send", targets)
            self.assertEqual("url:https://billing.example/audit" in targets, name == "run:enabled")
