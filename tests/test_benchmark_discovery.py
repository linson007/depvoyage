import unittest
from unittest.mock import patch

from benchmarks import benchmark_discovery as benchmark
from tests.support import AVAILABLE


class DiscoveryBenchmark(unittest.TestCase):
    def test_judgments_are_unambiguous(self):
        names = [name for catalog in benchmark.CATALOG.values() for name in catalog]
        self.assertEqual(len(names), len(set(names)))
        self.assertTrue(all(len(catalog) > 5 for catalog in benchmark.CATALOG.values()))
        for _, target in benchmark.REQUESTS:
            if target is not None:
                self.assertIn(target, names)

    def test_fifth_place_miss_and_false_positive(self):
        rows = [
            dict(kind="positive", rank=5),
            dict(kind="positive", rank=None),
            dict(kind="hidden", candidates=["visible but irrelevant"]),
            dict(kind="unsupported", candidates=[]),
        ]
        self.assertEqual(benchmark.summarize(rows), {
            "positives": 2, "top1": 0, "top5": 1,
            "hidden": {"total": 1, "empty": 0},
            "unsupported": {"total": 1, "empty": 1},
        })

    def test_hidden_candidate_fails_run(self):
        hit = dict(node="capability:salary advance", path="payroll/facts.depvoyage.jsonl", line=5)
        with patch.object(benchmark.graph, "restrict"), patch.object(
            benchmark.graph, "run", return_value={"matches": [hit]}
        ):
            with self.assertRaisesRegex(ValueError, "Out-of-scope"):
                benchmark.evaluate(None, "travel")

    @unittest.skipUnless(AVAILABLE, "Requires local MiniLM artifacts and semantic dependencies")
    def test_offline_scoped_retrieval(self):
        with patch.object(benchmark.semantic, "urlopen", side_effect=AssertionError):
            report = benchmark.run()
        summary = report["summary"]
        self.assertEqual(summary["positives"], 12)
        self.assertGreaterEqual(summary["top5"], 10)
        self.assertGreaterEqual(summary["hidden"]["empty"], 9)
        self.assertGreaterEqual(summary["unsupported"]["empty"], 6)
        for folder in benchmark.CATALOG:
            rows = [r for r in report["rows"] if r["folder"] == folder]
            self.assertEqual(len(rows), len(benchmark.REQUESTS))
            self.assertTrue(any(r["rank"] == 1 for r in rows))
            self.assertTrue(any(r["kind"] == "hidden" and not r["candidates"] for r in rows))
