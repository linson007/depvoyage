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

    def test_remote_pins_pages_and_later_batches(self):
        calls = []

        def run(**kw):
            calls.append(kw)
            return self.separate(**kw)

        run.remote = True
        snapshot = {}
        with patch.object(pr_report, "BATCH", 1):
            rows, _, *_ = pr_report.dependents(run, ["topic:orders", "topic:z"], set(), snapshot=snapshot)
        self.assertEqual(len(rows), 451)
        self.assertEqual([c["offset"] for c in calls], [0, 200, 400, 0])
        self.assertNotIn("expected_generation", calls[0])
        self.assertTrue(snapshot["generation"])
        for call in calls[1:]:
            self.assertEqual(call.get("expected_generation"), snapshot["generation"])

    def test_remote_detects_conflicting_or_changed_snapshot_metadata(self):
        def run(offset, **kw):
            page = self.separate(offset=offset, **kw)
            if snapshot_only:
                del page["analysis"]["generation"]
            if offset:
                page["snapshot_info"]["generation"] = "different"
            return page

        run.remote = True
        for snapshot_only in (False, True):
            with (
                self.subTest(snapshot_only=snapshot_only),
                self.assertRaisesRegex(ValueError, "snapshot changed"),
            ):
                pr_report.dependents(run, ["topic:orders"], set())

    def test_reject_invalid_continuation_before_requesting_another_page(self):
        page = self.separate(nodes=["topic:orders"])
        for invalid in (0, -1, True, "1", 201):
            with self.subTest(invalid=invalid), self.assertRaisesRegex(ValueError, "offset"):
                next(pr_report.impact_pages(lambda **kw: dict(page, next_offset=invalid), [], {}))

    def test_legacy_analysis_only_checks_tokens_without_sending_new_arguments(self):
        def run(**kw):
            self.assertNotIn("expected_generation", kw)
            page = self.separate(**kw)
            del page["snapshot_info"]
            if drift and kw["offset"]:
                page["analysis"]["generation"] = "changed"
            return page

        run.remote = True
        drift = False
        rows, notes, *_ = pr_report.dependents(run, ["topic:orders"], set())
        self.assertEqual(len(rows), 451)
        self.assertNotIn("unverified_snapshot", notes)
        drift = True
        with self.assertRaisesRegex(ValueError, "snapshot changed"):
            pr_report.dependents(run, ["topic:orders"], set())

    def test_remote_rejects_invalid_generation(self):
        for token in ("", "  ", 0, [], "x" * 513):
            with self.subTest(token=token), self.assertRaisesRegex(ValueError, "Invalid"):
                pr_report.page_generation({"snapshot_info": {"generation": token}})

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
