"""Keep local PR page boundaries, grants and diagnostics identical to individual queries."""

import sqlite3
import unittest
from unittest.mock import patch

from benchmarks.benchmark_pages import fixture
from tests.support import comparable
from depvoyage import graph, impact, pr_report


class ImpactPages(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        fixture(self.db, 451)

    def separate(self, **kw):
        return graph.run(self.db, "impact_summary", **kw)

    def test_node_and_team_pages(self):
        with self.db:
            self.db.execute("BEGIN")
            nodes = ["topic:orders", "topic:missing"]
            expected = list(pr_report.impact_pages(self.separate, nodes, {"detail": "files"}))
            with patch.object(impact, "traverse", wraps=impact.traverse) as walk:
                actual = list(pr_report.impact_pages(self.db, nodes, {"detail": "files"}))
                self.assertEqual(walk.call_count, 1)
            self.assertEqual(comparable(actual), comparable(expected))
            self.assertEqual([p["next_offset"] for p in actual], [200, 400, None])
            actual[0]["analysis"]["warnings"].append("changed")
            self.assertNotIn("changed", actual[1]["analysis"]["warnings"])
            for by in ("service", "team"):
                for i, page in enumerate(impact.node_pages(self.db, nodes, group_by=by, limit=100)):
                    self.assertEqual(
                        comparable(page),
                        comparable(self.separate(nodes=nodes, group_by=by, limit=100, offset=i * 100)),
                    )

    def test_pinned_transaction_and_scope(self):
        nodes = ["topic:orders"]
        with self.assertRaisesRegex(ValueError, "transaction"):
            list(pr_report.impact_pages(self.db, nodes, {}))
        with self.db:
            self.db.execute("BEGIN")
            self.assertEqual(
                pr_report.dependents(self.db, nodes, set()), pr_report.dependents(self.separate, nodes, set())
            )
        graph.restrict(self.db, ["svc1", "svc2"])
        with self.db:
            self.db.execute("BEGIN")
            scoped = pr_report.dependents(self.db, nodes, set())
            self.assertEqual([g["service"] for g in scoped[0]], ["svc1", "svc2"])
            self.assertEqual(scoped, pr_report.dependents(self.separate, nodes, set()))

    def test_exact_boundary_and_partial_page(self):
        with self.db:
            self.db.execute("BEGIN")
            for limit in (250, 451):
                with patch.object(pr_report, "MAX_SERVICES", limit):
                    groups, notes, *_ = pr_report.dependents(self.db, ["topic:orders"], set())
                    self.assertEqual(len(groups), limit)
                    self.assertEqual("service_limit" in notes, limit < 451)

    def test_page_limit(self):
        with self.assertRaises(ValueError):
            list(impact.node_pages(self.db, ["topic:orders"], limit=0))
        with self.db, patch.object(pr_report, "MAX_SERVICES", 200):
            self.db.execute("BEGIN")
            rows, notes, *_ = pr_report.dependents(self.db, ["topic:orders"], set())
            self.assertEqual(len(rows), 200)
            self.assertIn("service_limit", notes)
