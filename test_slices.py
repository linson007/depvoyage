import sqlite3
import tempfile
import unittest
from pathlib import Path

import engine
import graph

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
