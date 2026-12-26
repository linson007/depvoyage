"""Public compatibility checks for the 1.x MCP input surface and review workflow."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from tests.support import comparable
from depvoyage import engine, graph, web
from tests.test_hub import commit


class Compatibility(unittest.TestCase):
    def test_v1_mcp_inputs(self):
        frozen = json.loads(Path(__file__).with_name("mcp-v1.json").read_text())
        current = {t["name"]: t["inputSchema"] for t in graph.TOOLS}
        self.assertEqual(len(current), len(graph.TOOLS))
        self.assertEqual(set(current), set(graph.FUNCTIONS))
        self.assertLessEqual(set(frozen["compact"]), graph.COMPACT)
        self.assertLessEqual(graph.COMPACT, current.keys())
        for name, schema in frozen["tools"].items():
            with self.subTest(tool=name):
                live = current[name]
                self.assertEqual(live["type"], schema["type"])
                self.assertLessEqual(set(live["required"]), set(schema["required"]))
                for arg, spec in schema["properties"].items():
                    now = live["properties"][arg]
                    if "enum" in spec:
                        self.assertLessEqual(set(spec["enum"]), set(now["enum"]))
                    for key in ("minimum", "minItems", "minLength"):
                        if key in spec:
                            self.assertLessEqual(now[key], spec[key])
                    for key in ("maximum", "maxItems", "maxLength"):
                        if key in spec:
                            self.assertGreaterEqual(now[key], spec[key])
                    for key in (
                        "enum",
                        "minimum",
                        "minItems",
                        "minLength",
                        "maximum",
                        "maxItems",
                        "maxLength",
                        "pattern",
                    ):
                        if key not in spec:
                            self.assertNotIn(key, now)
                    for key in ("type", "items"):
                        self.assertEqual(spec.get(key), now.get(key))

    def test_review_shape_and_citations(self):
        with tempfile.TemporaryDirectory() as tmp:
            web.sample(Path(tmp))
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            engine.index(db, Path(tmp), code=True)
        paths = ["orders/api.py"]
        report = graph.run(db, "review_change", paths=paths)
        self.assertTrue(report["advisory"])
        self.assertEqual(report["mode"], "indexed")
        self.assertEqual(report["paths"], paths)
        impact = report["impact"]
        self.assertEqual(
            comparable(impact), comparable(graph.run(db, "impact_summary", paths=paths, limit=200))
        )
        self.assertTrue(impact["analysis"]["generation"])
        self.assertEqual(impact["analysis"]["working_tree"], "unchecked")
        self.assertEqual(impact["changed_owners"], ["team:shop/orders"])
        self.assertEqual(impact["totals"]["services"], 2)
        self.assertIn("orders/tests/test_cancel.py", [item["path"] for item in impact["tests"]["candidates"]])
        for service in impact["groups"]:
            fact = service["evidence"][0]
            self.assertEqual(fact["relation"], "consumes")
            self.assertEqual(fact["line"], 1)
            result = graph.run(db, "file_at", path=fact["path"], revision_id=fact["digest"], line=1, count=1)
            self.assertIn("order.cancelled", str(result))

    def test_root_checkout_local_callers(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "store"
            root.mkdir()
            web.sample(root)
            commit(root, 1700000000)
            home = root.parent / "home"
            web.Workspace(home, demo=False).add(root, {})
            (root / "orders/api.py").write_text("pass\n")
            cmd = [sys.executable, "-m", "depvoyage", "review", "--workspace", "store", "--home", str(home)]
            text = subprocess.check_output([*cmd, "--explain"], text=True, timeout=30)
            self.assertIn("Within changed services", text)
            self.assertIn("shipping/listener.py:1", text)
            result = json.loads(
                subprocess.check_output([*cmd, "--json", "--file", "orders/api.py"], text=True, timeout=30)
            )
            self.assertEqual(result["before"]["totals"]["services"], 0)
            self.assertGreater(result["before"]["totals"]["own_service_files"], 0)
            staged = json.loads(subprocess.check_output([*cmd, "--staged", "--json"], text=True, timeout=30))
            self.assertFalse(staged["paths"])

    def test_private_labels(self):
        from benchmarks.benchmark_review_labels import score

        with tempfile.TemporaryDirectory() as tmp:
            web.sample(Path(tmp))
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            engine.index(db, Path(tmp))
        first = json.dumps(
            dict(
                paths=["orders/api.py"],
                services=["warehouse", "shipping"],
                owners=["team:shop/shipping", "team:shop/warehouse"],
                tests=["orders/tests/test_cancel.py"],
                gaps=[],
            )
        )
        second = json.dumps(
            dict(paths=["missing.py"], services=[], owners=[], tests=[], gaps=["unknown_start"])
        )
        result = score(db, [first, second])
        self.assertEqual(result["no_service_controls"], 1)
        self.assertEqual(result["controls_with_predictions"], 0)
        self.assertEqual(result["counts"]["services"]["matched"], 2)
        self.assertEqual(result["counts"]["gaps"]["matched"], 1)
        self.assertNotIn("shipping", json.dumps(result))
        for invalid in [[], [first, first], ["{}"]]:
            with self.assertRaises(ValueError):
                score(db, invalid)
