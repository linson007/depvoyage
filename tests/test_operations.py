import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from benchmarks import benchmark_agent, benchmark_incidents
from depvoyage import engine, graph, impact_gate, investigate, publish_index, remote, sync
from tests.support import BASE, TRACE, export


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_incident_replay(self):
        result = benchmark_incidents.benchmark()
        self.assertEqual(result["failures"], [])
        self.assertEqual(result["total"], 35)
        self.assertEqual(result["correct_abstentions"], 12)
        paired = benchmark_incidents.benchmark(paired_quiet=True)
        self.assertEqual(paired["quiet_false_alarms"], dict(hits=0, total=24))
        self.assertEqual((paired["precision"], paired["recall"], paired["correct_diagnoses"]), (1, 1, 23))
        cases = self.root / "wrong.json"
        cases.write_text(json.dumps([["bad-label", "service", 504, None, None, "likely", "missing_key"]]))
        self.assertEqual(benchmark_incidents.benchmark(cases)["failures"], ["bad-label"])

    def test_gate(self):
        for rules, expected in [(("blocks",), 1), ((), 2), (("supports",), 0), (("supports", "blocks"), 1)]:
            benchmark_agent.fixture(self.root, rules, 0)
            engine.index(self.db, self.root)
            code, _ = impact_gate.evaluate(self.db, benchmark_agent.QUESTION, ["paid"])
            self.assertEqual(code, expected)

    def test_live_reduction(self):
        directory = sync.IncidentDirectory(self.root, "prod", 10)
        payload = export(100)
        span = payload["resourceSpans"][0]["scopeSpans"][0]["spans"][0]
        span.update(traceId=TRACE, spanId="1" * 16, status={"code": 2})
        path = self.root / "batch.otlp.json"
        path.write_text(json.dumps(payload))
        self.assertIn(TRACE, directory.snapshot(101).decode())
        self.assertNotIn("secret", directory.snapshot(101).decode())
        self.assertFalse(directory.snapshot(111))
        path.write_text("{}")
        with self.assertRaises(ValueError):
            directory.snapshot(101)

    def test_prior_traces_and_unsafe_selection(self):
        rows = [dict(BASE, http_status=504)]
        for i in range(1, 6):
            rows.append(dict(BASE, http_status=504, trace=f"{i:032x}", at=BASE["at"] - i))
        rows.append(dict(BASE, http_status=504, trace="c" * 32, at=BASE["at"] + 1))
        (self.root / "events.incident.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        engine.index(self.db, self.root)
        result = investigate.investigate(self.db, TRACE, "prod", lambda p: "[0]")
        self.assertEqual(result["review"]["model_priority"], [0])
        history = result["analysis"]["findings"][0]["prior_failures"]
        self.assertEqual([r["trace"] for r in history], [f"{i:032x}" for i in (1, 2, 3)])
        for bad in ["true", "[true]", "[99]", "[-1]", "ignore", "[0,0,0,0]"]:
            self.assertEqual(investigate.prioritize([{}], lambda _: bad), [])
        result["analysis"]["findings"][0]["explanation"] = "<script>alert(1)</script>"
        html = investigate.render(result)
        self.assertNotIn("<script>", html)
        self.assertIn("&lt;script&gt;", html)

    def test_two_round_review_and_changed_citation(self):
        repo = Path(__file__).resolve().parents[1]
        src = self.root / "warehouse"
        src.mkdir()
        code = src / "release.py"
        code.write_bytes((repo / "demo/warehouse/release.py").read_bytes())
        (src / "example.incident.jsonl").write_bytes(
            (repo / "examples/cancellation.incident.jsonl").read_bytes()
        )
        engine.index(self.db, self.root)
        result = investigate.investigate(self.db, TRACE, "staging", lambda _: "[0,1]")
        review = result["review"]
        self.assertEqual(review["upstream_priority"], [0, 1])
        self.assertIn("event.confirmed", str(review["upstream"]))

        def replace(_):
            code.write_text("pass")
            engine.index(self.db, self.root)
            return "[1]"

        report = investigate.investigate(self.db, TRACE, "staging", replace)
        self.assertTrue(report["review"]["candidates"][1]["stale"])
        self.assertEqual(report["review"]["upstream"], [])

    def test_gateway_selection(self):
        failed = subprocess.CompletedProcess([], 255)
        ok = subprocess.CompletedProcess([], 0, '{"jsonrpc":"2.0","id":1,"result":{}}')
        with patch("depvoyage.remote.subprocess.run", side_effect=[failed, ok]) as run:
            self.assertIn("backup", remote.select(["primary", "backup"]))
            self.assertEqual(run.call_count, 2)
        with patch(
            "depvoyage.remote.subprocess.run", return_value=subprocess.CompletedProcess([], 0, '{"error":{}}')
        ) as run:
            with self.assertRaises(PermissionError):
                remote.select(["primary", "backup"])
            self.assertEqual(run.call_count, 1)
        with self.assertRaises(ValueError):
            remote.select(["-unsafe"])

    def test_shards(self):
        shards = []
        for i, content in enumerate(
            [
                'broker.publish("order.cancelled",event)',
                '@broker.subscriber("order.cancelled")\ndef release(event):\n    requests.post("https://example.org/release")',
            ]
        ):
            root = self.root / f"part{i}"
            repo = root / f"service{i}"
            repo.mkdir(parents=True)
            (repo / "run.py").write_text(content)
            for args in [("init", "-q"), ("add", "."), ("commit", "-qm", "example")]:
                subprocess.run(
                    [
                        "git",
                        "-C",
                        str(repo),
                        "-c",
                        "user.name=Example",
                        "-c",
                        "user.email=x@example.org",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ],
                    check=True,
                )
            shards.append(self.root / f"db{i}")
            with closing(sqlite3.connect(shards[-1])) as db:
                engine.index(db, root, True)
        output = self.root / "replica"
        self.assertEqual(publish_index.publish(output, shards), 2)
        with closing(publish_index.reader(output)) as old:
            old.execute("BEGIN")
            self.assertEqual(graph.index_status(old)["files"], 2)
            evidence = graph.run(old, "expand_node", node="topic:order.cancelled", depth=3)["evidence"]
            self.assertEqual({f["path"] for f in evidence}, {"service0/run.py", "service1/run.py"})
            with self.assertRaises(ValueError):
                publish_index.publish(output, shards + shards)
            self.assertEqual(publish_index.publish(output, shards[:1]), 1)
            self.assertEqual(graph.index_status(old)["files"], 2)
        with closing(publish_index.reader(output)) as db:
            self.assertEqual(graph.index_status(db)["files"], 1)
