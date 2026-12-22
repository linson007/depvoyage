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
