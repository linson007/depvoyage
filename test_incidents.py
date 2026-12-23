import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

import engine
import graph
import incidents
from test_sync import export

TRACE = "a" * 32
SPAN = "1" * 16
CHILD = "2" * 16
BASE = dict(
    kind="span", trace=TRACE, span=SPAN, at=100 * 10**9, environment="prod", service="orders", error=True
)
WMS = dict(
    BASE, parent=SPAN, span=CHILD, service="warehouse", url="https://wms.example/release", at=101 * 10**9
)
SIGNAL = dict(kind="log", environment="prod", service="warehouse", at=102 * 10**9, signal="timeout")


class IncidentTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "ops/demo.incident.jsonl"
        self.path.parent.mkdir()
        (self.root / "warehouse").mkdir()
        (self.root / "warehouse/run.py").write_text(
            'requests.post("https://wms.example/release")\nrequests.post(other)'
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def index(self, *rows):
        self.path.write_text("".join(json.dumps(row) + "\n" for row in rows))
        return engine.index(self.db, self.root)

    def query(self, **kwargs):
        return graph.run(self.db, "diagnose_incident", trace=TRACE, environment="prod", **kwargs)

    def test_trace_and_signal_scopes(self):
        self.index(
            BASE,
            WMS,
            SIGNAL,
            dict(SIGNAL, trace="b" * 32),
            dict(SIGNAL, environment="dev"),
            dict(SIGNAL, service="other"),
            dict(SIGNAL, at=500 * 10**9),
            dict(SIGNAL, trace=TRACE),
        )
        result = self.query()
        self.assertEqual(result["candidates"], [1])
        self.assertEqual([r["line"] for r in result["evidence"]], [1, 2, 8, 3])
        self.assertEqual(result["reconciliation"][0]["callers"][0]["line"], 1)
        self.assertEqual(len(self.query(window=0)["evidence"]), 3)
        f = result["evidence"][1]
        self.assertIn(CHILD, graph.get_evidence(self.db, f["path"], 2, f["digest"])["untrusted_excerpt"])
        graph.restrict(self.db, ["ops"])
        self.assertEqual(self.query()["reconciliation"][0]["status"], "runtime_only")

    def test_access_and_deletion(self):
        self.index(WMS)
        self.assertEqual(self.query()["missing_parents"], [0])
        self.index(dict(WMS, error=False))
        self.assertFalse(self.query()["candidates"])
        self.path.unlink()
        engine.index(self.db, self.root)
        self.assertEqual(self.db.execute("SELECT count(*) FROM incidents").fetchone()[0], 0)
        self.index(BASE)
        graph.restrict(self.db, ["warehouse"])
        with self.assertRaises(ValueError):
            self.query()

    def test_invalid_and_duplicate(self):
        for bad in [
            dict(BASE, error=1),
            dict(BASE, trace="0" * 32),
            dict(WMS, url="https://user:pass@example.com"),
            dict(BASE, secret="raw"),
            dict(BASE, at=-1),
        ]:
            self.assertTrue(self.index(BASE, bad)["errors"])
            self.assertFalse(self.db.execute("SELECT * FROM incidents").fetchall())
        for rows in [(BASE, BASE), (WMS, dict(BASE, parent=CHILD))]:
            self.index(*rows)
            with self.assertRaises(ValueError):
                self.query()
        with self.assertRaises(ValueError):
            self.query(window=-1)

    def test_parallel_branches_and_truncation(self):
        other = dict(WMS, span="3" * 16)
        rows = [dict(SIGNAL, at=SIGNAL["at"] + i) for i in range(22)]
        self.index(BASE, WMS, other, *rows)
        result = self.query()
        self.assertEqual(result["candidates"], [1, 2])
        self.assertTrue(result["truncated"])
        self.assertEqual(len(result["evidence"]), 23)

    def test_git_refresh(self):
        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.root),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=test@example.org",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                check=True,
            )

        git("init", "-q")
        self.path.write_text(json.dumps(BASE))
        git("add", ".")
        git("commit", "-qm", "start")
        engine.index(self.db, self.root, True)
        self.assertEqual(self.query()["candidates"], [0])
        self.path.write_text(json.dumps(dict(BASE, error=False)))
        git("commit", "-qam", "change")
        self.assertEqual(engine.index(self.db, self.root, True)["reindexed"], 1)
        self.assertFalse(self.query()["candidates"])

    def test_convert(self):
        payload = export(100)
        resource = payload["resourceSpans"][0]
        resource["scopeSpans"][0]["spans"][0].update(traceId=TRACE, spanId=SPAN, status={"code": 2})
        payload["resourceLogs"] = [
            dict(
                resource=resource["resource"],
                scopeLogs=[
                    dict(
                        logRecords=[
                            dict(
                                traceId=TRACE, severityNumber=17, body="private", timeUnixNano="100000000000"
                            ),
                            dict(severityNumber=9),
                        ]
                    )
                ],
            )
        ]
        payload["resourceMetrics"] = [
            dict(
                resource=resource["resource"],
                scopeMetrics=[
                    dict(
                        metrics=[
                            dict(
                                name="latency",
                                gauge=dict(
                                    dataPoints=[dict(asInt="11", timeUnixNano="100"), dict(asDouble=10)]
                                ),
                            )
                        ]
                    )
                ],
            )
        ]
        payload["alerts"] = [
            dict(
                status="firing",
                labels=dict(environment="prod", service="orders", alertname="HighLatency"),
                startsAt="2026-01-01T00:00:00Z",
            )
        ]
        rows = list(incidents.convert(payload, "prod", metric="latency", above=10))
        self.assertEqual([r["kind"] for r in rows], ["span", "log", "metric", "alert"])
        self.assertNotIn("private", str(rows))
        self.assertNotIn("secret", str(rows))
        self.assertFalse(list(incidents.convert(payload, "dev")))
        event = dict(
            kind="EventList",
            items=[dict(type="Warning", lastTimestamp="2026-01-01T00:00:00Z", reason="BackOff")],
        )
        self.assertEqual(next(incidents.convert(event, "prod", "orders"))["signal"], "BackOff")
