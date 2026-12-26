import importlib.util
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine, graph
from tests.support import BASE, CHILD, SIGNAL, SPAN, TRACE, WMS


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "ops").mkdir()
        (self.root / "app").mkdir()
        (self.root / "app/release.py").write_text(
            'def release(event):\n    if event.confirmed:\n        requests.post("https://wms.example/release",json=event)\n'
            "def order(e):\n    release(e)\n"
        )
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def index(self, *rows):
        (self.root / "ops/demo.incident.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
        self.assertFalse(engine.index(self.db, self.root)["errors"])

    def call(self, name, **kwargs):
        return graph.run(self.db, name, trace=TRACE, environment="prod", **kwargs)

    def test_evidence_and_scope(self):
        self.index(BASE, dict(WMS, http_status=504), dict(SIGNAL, trace=TRACE, span=CHILD))
        result = self.call("explain_root_cause")
        self.assertEqual(result["primary"]["span"], CHILD)
        branch = result["branches"][0]
        hops = branch["hops"]
        self.assertEqual([h["event"]["service"] for h in hops], ["warehouse", "orders"])
        self.assertEqual(hops[0]["caller"]["context"]["controls"], [[2, "true"]])
        self.assertTrue(any(e["line"] == 5 for e in hops[0]["dependencies"]))
        check = self.call("evaluate_hypothesis", span=CHILD, mechanism="timeout")
        self.assertEqual(check["verdict"], "likely")
        self.assertEqual(len(check["support"]), 2)
        for ref in check["support"] + hops[0]["dependencies"]:
            graph.get_evidence(self.db, ref["path"], ref["line"], ref["digest"])
        graph.restrict(self.db, ["ops"])
        self.assertNotIn("app/release.py", str(self.call("explain_root_cause")))

    def test_rank_and_continue(self):
        third = "3" * 16
        self.index(BASE, WMS, dict(WMS, span=third, http_status=504))
        start = self.call("start_investigation")
        self.assertIsNone(start["primary"])
        first = self.call("next_investigation_step")["step"]
        self.assertEqual(first, start["queue"][0])
        self.assertEqual(first["span"], third)
        context = first["observation_context"]
        self.assertEqual(context["node"], "service:warehouse")
        self.assertEqual(context["environment"], WMS["environment"])
        result = graph.run(self.db, "reconcile", **context, max_age_seconds=60)
        self.assertEqual(result["window"]["as_of"], context["as_of"])
        self.assertEqual(result["window"]["environment"], WMS["environment"])
        cursor = dict(after=third, expected_generation=start["snapshot_info"]["generation"])
        self.assertEqual(self.call("next_investigation_step", **cursor)["step"]["span"], CHILD)
        self.assertIsNone(self.call("next_investigation_step", after=CHILD)["step"])
        self.assertEqual(
            self.call("evaluate_hypothesis", span=third, mechanism="timeout")["verdict"], "observed_only"
        )
        self.index(dict(BASE, error=False))
        with self.assertRaisesRegex(ValueError, "Restart"):
            self.call("next_investigation_step", **cursor)
        with self.assertRaises(ValueError):
            self.call("next_investigation_step", after=third)
        self.assertEqual(self.call("explain_root_cause")["branches"], [])

    def test_conflict_and_ambiguous_endpoint(self):
        (self.root / "app/other.py").write_text('requests.get("https://wms.example/release")\n')
        self.index(BASE, dict(WMS, http_status=401), dict(SIGNAL, trace=TRACE, span=CHILD))
        result = self.call("evaluate_hypothesis", span=CHILD, mechanism="timeout")
        self.assertIsNone(result["primary"])
        self.assertEqual(result["verdict"], "conflicting")
        self.assertEqual(result["alternatives"]["authentication"][0]["span"], CHILD)
        self.assertEqual(
            self.call("evaluate_hypothesis", span=CHILD, mechanism="dns_failure")["verdict"], "unsupported"
        )
        hop = self.call("trace_failure_cause", span=CHILD)["hops"][0]
        self.assertEqual(hop["skip"], "ambiguous_endpoint")
        self.assertFalse(hop["dependencies"])

    def test_mcp(self):
        self.index(BASE, dict(WMS, http_status=504))
        msg = dict(jsonrpc="2.0", method="tools/call", params=dict(name="evaluate_hypothesis"))
        self.assertIsNone(engine.dispatch(self.db, msg))
        msg["id"] = 1
        for args in [dict(mechanism="bad"), dict(span=SPAN), dict(extra=True), dict(environment="dev"), {}]:
            msg["params"]["arguments"] = dict(
                dict(trace=TRACE, environment="prod", span=CHILD, mechanism="timeout"), **args
            )
            self.assertEqual(bool(engine.dispatch(self.db, msg)["result"].get("isError")), bool(args))

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "Requires optional YAML parser")
    def test_workload_lead_without_downstream_span(self):
        url = "http://warehouse.shop.svc.cluster.local:8080/release"
        (self.root / "app/release.py").write_text(f'def send():\n    requests.get("{url}")\n')
        (self.root / "app/k8s").mkdir()
        (self.root / "app/k8s/warehouse.yaml").write_text("""apiVersion: v1
kind: Service
metadata: {name: warehouse, namespace: shop}
spec:
  selector: {app: warehouse}
  ports: [{port: 8080}]
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: warehouse, namespace: shop}
spec:
  template:
    metadata:
      labels: {app: warehouse}
""")
        self.index(dict(BASE, http_status=504, url=url))
        report = self.call("explain_root_cause")
        self.assertEqual(report["primary"]["service"], "orders")
        leads = report["branches"][0]["hops"][0]["workload_candidates"]
        self.assertEqual([e["relation"] for e in leads], ["service_dns", "selects_workload"])

    def test_praxis_scoring(self):
        from benchmarks.benchmark_praxis import audit, replay, targets

        service = dict(id="warehouse-service-1", kind="Service", root_cause=True)
        config = dict(id="config-1", kind="ConfigMap", root_cause=True)
        labels = [dict(id="1", groups=[service]), dict(id="2", groups=[config, service])]
        truth = targets(labels)
        self.assertEqual(audit(truth)["single_service"], 1)
        self.index(BASE, dict(WMS, http_status=504), dict(BASE, trace="b" * 32, error=False))
        case = dict(id="1", environment="prod", trace=TRACE)
        captures = dict(
            services={"warehouse": service["id"]}, cases=[case, dict(case, id="2", trace="b" * 32)]
        )
        result = replay(self.db, truth, captures)
        self.assertEqual((result["exact"], result["abstentions"]), (1, 1))
        captures["cases"] = [dict(case, id="2")]
        self.assertEqual(replay(self.db, truth, captures)["exact"], 0)
        captures["cases"].append(case)
        with self.assertRaises(ValueError):
            replay(self.db, truth, captures)

    def test_frame_without_url_and_recovery(self):
        frame = dict(file="app/release.py", line=3)
        self.index(dict(BASE, frame=frame, failure="timeout"))
        hop = self.call("explain_root_cause")["branches"][0]["hops"][0]
        self.assertEqual(hop["frame_context"]["controls"], [[2, "true"]])
        self.index(
            BASE,
            dict(WMS, method="POST", http_status=504, end=WMS["at"] + 1),
            dict(WMS, method="POST", span="4" * 16, error=False, ok=True, resend=1, at=WMS["at"] + 2),
        )
        result = self.call("explain_root_cause")
        self.assertIsNone(result["primary"])
        self.assertIn("later_success", result["gaps"])
        self.assertEqual(result["resends"][0]["attempts"][1]["resend"], 1)

    def test_guided_replay(self):
        from benchmarks.benchmark_incidents import DEFAULT, build
        from depvoyage.incidents import convert

        rows = []
        cases = json.loads(DEFAULT.read_text())
        for i, (_, service, code, error, exception, _, _, *variant) in enumerate(cases, 1):
            rows.extend(convert(build(f"{i:032x}", service, code, error, exception, *variant), "test"))
        self.index(*rows)
        for i, (name, service, _, _, _, status, cause, *_) in enumerate(cases, 1):
            with self.subTest(name=name):
                result = graph.run(self.db, "explain_root_cause", trace=f"{i:032x}", environment="test")
                self.assertEqual(result["status"], status)
                if not cause:
                    self.assertIsNone(result["primary"])
                    continue
                self.assertEqual(result["primary"]["service"], service)
                self.assertEqual(
                    [
                        h["mechanism"]
                        for h in result["branches"][0]["hypotheses"]
                        if h["verdict"] == "likely" and h["support"]
                    ],
                    [cause],
                )
