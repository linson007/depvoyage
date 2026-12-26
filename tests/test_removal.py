"""Business requirement and candidate contract retirement are independent evidence."""

import sqlite3
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine, graph, web

TOPIC = "topic:order.cancelled"


class Retirement(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        web.sample(self.root)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        engine.index(self.db, self.root)
        self.requirement = "Allow partial order cancellation"

    def plan(self, remove, **kwargs):
        return graph.run(
            self.db, "plan_business_change", requirement=self.requirement, remove=remove, **kwargs
        )

    def test_subscribers_and_blocking_policy(self):
        self.db.execute("PRAGMA query_only=ON")
        result = self.plan(TOPIC, conditions=["paid", "before_dispatch"])
        self.assertEqual(result["assessment"], "blocked")
        preview = result["removal"]
        self.assertTrue(preview["in_requirement_evidence"])
        self.assertEqual(preview["status"], "review_consumers")
        self.assertEqual(preview["providers"][0]["path"], "orders/api.py")
        self.assertEqual(preview["providers"][0]["owners"], ["team:shop/orders"])
        self.assertEqual(preview["impact"]["totals"]["services"], 2)
        for group in preview["impact"]["groups"]:
            fact = group["evidence"][0]
            self.assertEqual(fact["relation"], "consumes")
            self.assertEqual(len(fact["digest"]), 64)
        review = graph.run(
            self.db, "review_change", paths=["orders/api.py"], requirement=self.requirement, remove=TOPIC
        )
        self.assertEqual(review["removal"], preview)
        self.assertEqual(review["policy"]["assessment"], "needs_confirmation")

    def test_scope_unknown_and_ambiguity(self):
        (self.root / "shipping/second.py").write_text('def emit(): broker.publish("order.cancelled",1)\n')
        engine.index(self.db, self.root)
        self.assertIn("multiple_declarations", self.plan(TOPIC)["removal"]["gaps"])
        graph.restrict(self.db, ["orders"])
        result = self.plan(TOPIC)["removal"]
        self.assertNotIn("shipping/", str(result))
        self.assertIn("no_visible_consumers", result["gaps"])
        self.assertIn("outside_requirement_evidence", result["gaps"])
        self.assertEqual(result["status"], "unknown")
        missing = self.plan("topic:unknown")["removal"]
        self.assertIn("no_visible_declaration", missing["gaps"])

    def test_required_field(self):
        with self.db:
            self.db.executemany(
                "INSERT INTO edges VALUES('orders/api.py','schema:Order',?,'field:Order.id',1)",
                [("declares_field",), ("requires_field",)],
            )
        result = self.plan("field:Order.id")
        self.assertEqual(result["assessment"], "blocked")
        self.assertEqual(result["removal"]["status"], "required_field")
        self.assertEqual(result["removal"]["required_by"][0]["line"], 1)
        self.assertIn("field_usage_incomplete", result["removal"]["gaps"])

    def test_route_uses_exact_resolved_handler(self):
        (self.root / "cart").mkdir()
        (self.root / "cart/main.py").write_text(
            'def submit(): requests.post("http://orders/v1/orders/cancel")\n'
            'def unrelated(): requests.get("http://orders/v1/orders/cancel")\n'
        )
        engine.index(self.db, self.root)
        result = self.plan("route:POST /v1/orders/cancel")["removal"]
        self.assertEqual(result["status"], "review_consumers")
        self.assertEqual(result["impact"]["totals"]["services"], 1)
        group = result["impact"]["groups"][0]
        self.assertEqual(group["service"], "cart")
        self.assertEqual([fact["line"] for fact in group["evidence"]], [1])
        self.assertIn("service-http:POST orders/v1/orders/cancel", result["nodes"])
        graph.restrict(self.db, ["orders"])
        scoped = self.plan("route:POST /v1/orders/cancel")["removal"]
        self.assertNotIn("cart/", str(scoped))
        self.assertEqual(scoped["status"], "unknown")

    def test_route_and_validation(self):
        plan = self.plan("route:POST /v1/orders/cancel")
        self.assertEqual(plan["removal"]["providers"][0]["line"], 1)
        self.assertIn("no_visible_consumers", plan["removal"]["gaps"])
        for node, kwargs in [
            (TOPIC, dict(mode="graphify")),
            (TOPIC, dict(field="field:a", new_type="string")),
            ("bogus", {}),
            ("topic:", {}),
        ]:
            with self.assertRaises(ValueError):
                self.plan(node, **kwargs)
        with self.assertRaises(ValueError):
            graph.run(self.db, "review_change", paths=["orders/api.py"], remove=TOPIC)
