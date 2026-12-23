import errno
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import benchmark_agent
from depvoyage import engine, gateway, graph


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.root = Path(tmp.name)
        benchmark_agent.fixture(self.root, ("blocks", "supports"), 0)
        engine.index(self.db, self.root)

    def investigate(self, **kwargs):
        return graph.run(
            self.db, "investigate_change", requirement=benchmark_agent.QUESTION, conditions=["paid"], **kwargs
        )

    def test_progressive_and_budget(self):
        report = self.investigate()
        self.assertEqual(report["assessment"], "blocked")
        self.assertEqual(report["items"][0]["status"], "conflict")
        self.assertEqual(len(report["items"][0]["proofs"]), 2)
        self.assertEqual(report["depths"], [3, 6])
        self.assertTrue(any(item.get("inputs") == [["event", 2]] for item in report["items"]))
        for size in [512, 650, 1024, 2048, 4096]:
            report = self.investigate(token_budget=size)
            self.assertLessEqual(len(json.dumps(report)), size)
            self.assertEqual(report["blocker_count"], 1)
            if size == 512:
                self.assertGreater(report["omitted"], 0)
        for size in [True, 0, 511, 65537, 3.0]:
            with self.assertRaises(ValueError):
                self.investigate(token_budget=size)

    def test_hidden_policy(self):
        graph.restrict(self.db, ["orders", "warehouse"])
        result = self.investigate()
        self.assertEqual(result["depths"], [3])
        self.assertEqual(result["blocker_count"], 0)
        self.assertEqual(result["assessment"], "needs_confirmation")
        self.assertNotIn("partners/", str(result))

    def test_cases(self):
        self.assertEqual(benchmark_agent.benchmark(noise=1)["scripted"]["correct"], 8)

    def test_retry_only_pre_send(self):
        with patch("depvoyage.gateway.socket.socket") as sockets:
            first, second = sockets.return_value, unittest.mock.Mock()
            sockets.side_effect = [first, second]
            first.connect.side_effect = ConnectionRefusedError(errno.ECONNREFUSED, "busy")
            self.assertIs(gateway.connect("local"), second)
            first.close.assert_called_once()
            first.sendall.assert_not_called()
            second.connect.assert_called_once()
        with patch("depvoyage.gateway.socket.socket") as sockets:
            sockets.return_value.connect.side_effect = PermissionError(errno.EACCES, "denied")
            with self.assertRaises(PermissionError):
                gateway.connect("local")
            sockets.assert_called_once()

    def test_worker_limits(self):
        for limit in [0, 129]:
            with self.assertRaises(ValueError):
                gateway.Gateway(self.root, self.root, self.root, self.root, workers=limit)
