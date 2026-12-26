"""Review guidance must stay scoped, advisory and reproducible from the index."""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine, graph, review_guidance, web


class Guidance(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        web.sample(self.root)

    def review(self, **kwargs):
        return graph.run(self.db, "review_change", paths=["orders/api.py"], **kwargs)

    def test_condition_coverage_and_policy_edits(self):
        body = dict(
            source="url:https://policy.example/ship",
            relation="supports",
            target="capability:partial order cancellation",
            expires="2000-01-01",
        )
        extra = self.root / "partners/old.depvoyage.jsonl"
        extra.write_text(json.dumps(body))
        engine.index(self.db, self.root)
        report = self.review()
        self.assertFalse(report["summary"]["policy_checked"])
        self.assertFalse(report["summary"]["blockers"])
        by_state = {p["applicability"]: p for p in report["related_policies"]}
        self.assertEqual(by_state["expired"]["expires"], "2000-01-01")
        self.assertIn("paid", by_state["needs_conditions"]["missing_conditions"])
        report = self.review(
            requirement="Allow partial order cancellation", conditions=["paid", "before_dispatch"]
        )
        self.assertTrue(any(p["applicability"] == "conditions_met" for p in report["related_policies"]))
        self.assertTrue(report["summary"]["blockers"])
        edited = graph.run(self.db, "review_change", paths=["partners/old.depvoyage.jsonl"])
        self.assertIn("expired", {p["applicability"] for p in edited["related_policies"]})
        graph.restrict(self.db, ["orders"])
        self.assertEqual(self.review()["related_policies"], [])

    def test_mapping_suggestions_are_visible_contracts_only(self):
        (self.root / "orders/new.py").write_text('broker.publish("invoice.new", event)\n')
        engine.index(self.db, self.root)
        report = graph.run(self.db, "review_change", paths=["orders/api.py", "orders/new.py"])
        targets = {m["target"] for m in report["mapping_suggestions"]}
        self.assertIn("topic:invoice.new", targets)
        self.assertNotIn("route:POST /v1/orders/cancel", targets)
        (self.root / "partners/invoice.depvoyage.jsonl").write_text(
            json.dumps(dict(source="capability:invoice", relation="implements", target="topic:invoice.new"))
        )
        engine.index(self.db, self.root)
        self.assertFalse(graph.run(self.db, "review_change", paths=["orders/new.py"])["mapping_suggestions"])

    def test_declared_runners_do_not_copy_manifest_scripts(self):
        (self.root / "package.json").write_text('{"scripts":{"test":"parent"}}')
        (self.root / "orders/package.json").write_text(
            '{"scripts":{"test:unit":"private-runner","test:bad":"other"}}'
        )
        (self.root / "orders/pyproject.toml").write_text(
            '[tool.pytest.ini_options]\ntestpaths=["tests"]\n[tool.tox]\n'
        )
        engine.index(self.db, self.root, code=True)
        report = self.review()
        commands = report["test_commands"]
        self.assertIn("npm run test:unit", {c["command"] for c in commands})
        self.assertNotIn("npm test", {c["command"] for c in commands})
        self.assertNotIn("private-runner", str(commands))
        self.assertTrue(all(c["directory"] == "orders" for c in commands))
        self.assertEqual(
            graph.run(self.db, "suggest_tests", paths=report["paths"])["test_commands"], commands
        )
        try:
            import tomllib
        except ImportError:
            try:
                import tomli as tomllib
            except ImportError:
                return
        self.assertTrue(tomllib)
        self.assertEqual(
            {c["command"] for c in commands}, {"npm run test:unit", "python -m pytest", "python -m tox"}
        )

    def test_proposal_matches_only_same_listener_and_reports_literal_versions(self):
        (self.root / "orders/package.json").write_text('{"dependencies":{"example":"^2.0.0"}}')
        engine.index(self.db, self.root)
        self.db.execute("""INSERT INTO edges SELECT path,src,rel,'topic:replacement',line
                       FROM edges WHERE path='shipping/listener.py' AND rel='consumes'""")
        report = graph.run(
            self.db,
            "simulate_proposal",
            operation="rename_event",
            node="topic:order.cancelled",
            replacement="topic:replacement",
        )
        self.assertEqual(
            [r["status"] for r in report["details"]["subscriptions"]], ["both_topics", "replacement_not_seen"]
        )
        for version, status in (("^2.0.0", "same_text"), ("2.0.0", "different_text")):
            change = graph.run(
                self.db,
                "simulate_proposal",
                operation="upgrade_library",
                node="npm:example",
                replacement=version,
            )
            self.assertEqual(change["details"]["version_comparison"][0]["comparison"], status)
            self.assertIn("version_and_binary_compatibility", change["gaps"])

    def test_guidance_is_stable_and_preserves_base_context(self):
        rows = review_guidance.guidance(["base_parse_errors", "unknown", "base_parse_errors"])
        self.assertEqual(len(rows), 2)
        self.assertIn("Base revision", rows[0]["action"])
        self.assertTrue(rows[1]["action"])
        self.assertEqual(list(review_guidance.runners("package.json", '{"scripts":null}')), [])
