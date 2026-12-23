import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import engine
import graph
import incidents
from test_incidents import BASE, WMS, TRACE, CHILD, SIGNAL
from test_sync import export


class RootCauseTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "ops").mkdir()
        (self.root / "app").mkdir()
        (self.root / "app/release.py").write_text(
            'def release(event):\n    if event.confirmed:\n        requests.post("https://wms.example/release",json=event)\n'
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def index(self, *rows):
        (self.root / "ops/demo.incident.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertFalse(engine.index(self.db, self.root)["errors"])

    def report(self):
        return graph.run(self.db, "diagnose_incident", trace=TRACE, environment="prod")

    def test_chain_and_code_context(self):
        self.index(BASE, dict(WMS, http_status=504), dict(SIGNAL, trace=TRACE, span=CHILD))
        result = self.report()
        a = result["analysis"]
        self.assertEqual((a["status"], a["primary_site"]), ("likely", 1))
        finding = a["findings"][0]
        self.assertEqual(finding["cause"], "timeout")
        self.assertEqual(finding["support"], {"timeout": [1, 2]})
        self.assertEqual(finding["ancestry"], [1, 0])
        self.assertIn("deadline", finding["next_check"])
        call = result["reconciliation"][finding["reconciliation"]]["callers"][0]
        self.assertEqual(call["context"]["controls"], [[2, "true"]])
        self.assertEqual(call["context"]["definitions"], [["event", 1]])
        self.assertIn(
            "requests.post", graph.get_evidence(self.db, call["path"], 3, call["digest"])["untrusted_excerpt"]
        )
        graph.restrict(self.db, ["ops"])
        self.assertFalse(self.report()["reconciliation"][0]["callers"])
        self.assertNotIn("app/release.py", str(self.report()))

    def test_context_cannot_supply_a_cause(self):
        for signal in [
            SIGNAL,
            dict(SIGNAL, trace=TRACE),
            dict(SIGNAL, trace=TRACE, span="9" * 16),
            dict(SIGNAL, trace=TRACE, span=CHILD, service="other"),
            dict(SIGNAL, trace=TRACE, span=CHILD, kind="log", signal="severity-17"),
        ]:
            self.index(BASE, WMS, signal)
            result = self.report()["analysis"]
            self.assertEqual(result["status"], "inconclusive")
            self.assertIsNone(result["primary_site"])
            self.assertFalse(result["findings"][0]["support"])

    def test_uncertainty(self):
        failure = dict(WMS, failure="dns_failure")
        for rows, status in [
            ([BASE, failure, dict(SIGNAL, trace=TRACE, span=CHILD)], "conflicting_evidence"),
            ([failure], "inconclusive"),
            ([dict(BASE, error=False), failure], "inconclusive"),
            ([BASE, failure, dict(failure, span="3" * 16)], "multiple_candidates"),
            ([BASE, dict(WMS, http_status=500)], "inconclusive"),
            ([dict(BASE, error=False)], "no_observed_failure"),
            ([BASE, failure] + [SIGNAL] * 21, "inconclusive"),
            ([dict(BASE, error=False, http_status=503)], "inconclusive"),
        ]:
            self.index(*rows)
            result = self.report()["analysis"]
            self.assertEqual(result["status"], status)
            self.assertIsNone(result["primary_site"])

    def test_mechanisms(self):
        for status, expected in [
            (401, "authentication"),
            (403, "authorization"),
            (429, "rate_limit"),
            (503, "unavailable"),
        ]:
            self.index(BASE, dict(WMS, http_status=status))
            self.assertEqual(self.report()["analysis"]["findings"][0]["cause"], expected)
        for row in [dict(BASE, http_status=200), dict(BASE, failure="arbitrary"), dict(SIGNAL, span=CHILD)]:
            with self.assertRaises(ValueError):
                incidents.normalize(row)

    def test_reduced_otlp(self):
        payload = export(100)
        r = payload["resourceSpans"][0]
        span = r["scopeSpans"][0]["spans"][0]
        span.update(traceId=TRACE, spanId=CHILD, status={"code": 2})
        span["attributes"] += [
            {"key": "http.response.status_code", "value": {"intValue": "504"}},
            {"key": "error.type", "value": {"stringValue": "java.net.SocketTimeoutException"}},
        ]
        attrs = [
            {"key": "exception.type", "value": {"stringValue": "requests.exceptions.ReadTimeout"}},
            {"key": "exception.message", "value": {"stringValue": "private"}},
        ]
        span["events"] = [dict(name="exception", attributes=attrs)]
        payload["resourceLogs"] = [
            dict(
                resource=r["resource"],
                scopeLogs=[
                    dict(
                        logRecords=[
                            dict(
                                traceId=TRACE,
                                spanId=CHILD,
                                timeUnixNano="101000000000",
                                severityNumber=17,
                                attributes=attrs,
                            )
                        ]
                    )
                ],
            )
        ]
        rows = list(incidents.convert(payload, "prod"))
        self.assertNotIn("private", str(rows))
        self.assertNotIn("secret", str(rows))
        self.assertEqual(rows[0]["failure"], "timeout")
        self.assertEqual(rows[0]["http_status"], 504)
        self.index(*rows)
        self.assertEqual(self.report()["analysis"]["findings"][0]["support"], {"timeout": [0, 1, 2]})

    def test_mcp_after_index_update(self):
        self.index(BASE, dict(WMS, failure="timeout"))
        request = dict(
            jsonrpc="2.0",
            method="tools/call",
            params=dict(name="diagnose_incident", arguments=dict(trace=TRACE, environment="prod")),
        )
        self.assertIsNone(engine.dispatch(self.db, request))

        def call():
            return engine.dispatch(self.db, dict(request, id=5))["result"]

        self.assertIn("timeout", call()["content"][0]["text"])
        self.index(BASE, dict(WMS, failure="connection_refused"))
        self.assertNotIn("timeout", call()["content"][0]["text"])
        request["params"]["arguments"]["trace"] = "bad"
        self.assertTrue(call()["isError"])
