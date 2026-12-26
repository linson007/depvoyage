import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine, graph, incidents
from tests.support import BASE, CHILD, SIGNAL, TRACE, WMS, export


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

    def test_same_url_and_different_methods(self):
        self.index(
            BASE,
            dict(WMS, method="POST", http_status=504, revision="b" * 40),
            dict(WMS, span="3" * 16, method="GET", error=False),
        )
        self.db.execute("INSERT INTO revisions(prefix,head) VALUES('app/',?)", ("a" * 40,))
        result = self.report()
        get, post = result["reconciliation"]
        self.assertEqual((get["method"], get["callers"]), ("GET", []))
        self.assertEqual((post["method"], post["status"]), ("POST", "endpoint_match"))
        finding = result["analysis"]["findings"][0]
        self.assertEqual(finding["reconciliation"], 1)
        self.assertEqual(finding["sources"][0]["deployment"], "mismatch")
        self.assertNotIn("changed_from", finding["sources"][0])
        self.assertIn("deployed revision", finding["next_check"])

    def test_same_url_and_method_keep_the_emitting_service(self):
        (self.root / "depvoyage.services.json").write_text(
            json.dumps(
                {
                    "services": [
                        {"name": "warehouse", "path": "app"},
                        {"name": "billing", "path": "other"},
                    ]
                }
            )
        )
        call = 'requests.post("https://wms.example/release")'
        (self.root / "other").mkdir()
        (self.root / "other/run.py").write_text(call)
        (self.root / "app/test_run.py").write_text(call)
        (self.root / "loose.py").write_text(call)
        self.index(
            BASE,
            dict(WMS, method="POST", http_status=504),
            dict(WMS, method="POST", span="3" * 16, service="billing", error=False),
        )
        result = self.report()
        links = {r["service"]: r for r in result["reconciliation"]}
        self.assertEqual(set(links), {"warehouse", "billing"})
        for name, path in (("warehouse", "app/release.py"), ("billing", "other/run.py")):
            row = links[name]
            self.assertEqual(row["caller_identity"], "visible_mapping")
            self.assertEqual([c["path"] for c in row["callers"]], [path])
            self.assertEqual(row["callers"][0]["service_site"]["path"], "depvoyage.services.json")
        failure = result["analysis"]["findings"][0]
        self.assertEqual(result["reconciliation"][failure["reconciliation"]]["service"], "warehouse")
        self.assertEqual([f["path"] for f in failure["sources"]], ["app/release.py"])
        graph.restrict(self.db, ["ops", "app"])
        scoped = self.report()
        self.assertNotIn("other/run.py", str(scoped))
        self.assertNotIn("test_run.py", str(scoped))
        self.assertNotIn("depvoyage.services.json", str(scoped))
        self.assertTrue(all(r["caller_identity"] == "unverified" for r in scoped["reconciliation"]))

    def test_other_service_literal_cannot_override_mapped_template(self):
        (self.root / "app/depvoyage.services.json").write_text(
            json.dumps({"services": [{"name": "warehouse", "path": "."}]})
        )
        (self.root / "app/release.py").write_text('requests.post("https://wms.example/{action}")')
        (self.root / "ops/unassigned.py").write_text('requests.post("https://wms.example/release")')
        (self.root / "app/test_release.py").write_text('requests.post("https://wms.example/release")')
        self.index(BASE, dict(WMS, method="POST", http_status=504))
        row = self.report()["reconciliation"][0]
        self.assertEqual(row["status"], "template_match")
        self.assertEqual(row["callers"][0]["path"], "app/release.py")
        graph.restrict(self.db, ["ops"])
        scoped = self.report()["reconciliation"][0]
        self.assertEqual(scoped["caller_identity"], "unverified")
        self.assertEqual(scoped["callers"][0]["path"], "ops/unassigned.py")

    def test_unique_template_and_conflicts(self):
        client = self.root / "app/template.py"
        client.write_text('requests.post("https://wms.example/items/{id}/release")\n')
        url = "https://wms.example/items/34/release"
        event = dict(WMS, url=url, method="POST", http_status=504)
        self.index(BASE, event)
        link = self.report()["reconciliation"][0]
        self.assertEqual((link["status"], link["template"]), ("template_match", "/items/{}/release"))
        self.assertEqual(link["callers"][0]["path"], "app/template.py")
        for miss in (
            dict(WMS, url=url),
            dict(event, method="GET"),
            dict(event, url=url.replace("example/", "example:8080/")),
            dict(event, url=url.replace("34", "34/extra")),
        ):
            self.index(BASE, miss)
            self.assertEqual(self.report()["reconciliation"][0]["status"], "runtime_only")
        client.write_text(client.read_text() + 'requests.post("https://wms.example/items/34/{op}")\n')
        self.index(BASE, event)
        link = self.report()["reconciliation"][0]
        self.assertEqual((link["status"], link["callers"]), ("ambiguous_template", []))
        client.write_text(client.read_text() + f'requests.post("{url}")\n')
        self.index(BASE, event)
        self.assertEqual(self.report()["reconciliation"][0]["callers"][0]["line"], 3)
        graph.restrict(self.db, ["ops"])
        self.assertEqual(self.report()["reconciliation"][0]["status"], "runtime_only")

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
