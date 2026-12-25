"""Offline provider contract, access boundary and MCP regression tests."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from depvoyage import dashboard, engine, graph, providers

CAP = "capability:partial order cancellation"
WMS = "url:https://wms.example/release"
QUESTION = "Allow partial order cancellation"
CALLER = "python:orders/app.py.submit"
CALLEE = "python:warehouse/app.py.release"


def graphify():
    return {
        "nodes": [
            {"id": key, "_callable": True, "label": key + "()", "source_file": path}
            for key, path in (("submit", "orders/app.py"), ("release", "warehouse/app.py"))
        ],
        "links": [
            {
                "source": "submit",
                "target": "release",
                "relation": "calls",
                "source_file": "orders/app.py",
                "source_location": "L2",
                "confidence": "INFERRED",
            }
        ],
    }


def repowise():
    return {
        "version": 20,
        "contracts": [
            {
                "repo": repo,
                "contract_id": "http::POST::/release",
                "contract_type": "http",
                "role": role,
                "file_path": "app.py",
                "symbol_id": "app.py::" + fn,
                "line": 2,
                "confidence": 0.85,
            }
            for repo, role, fn in (("orders", "consumer", "submit"), ("warehouse", "provider", "release"))
        ],
        "contract_links": [
            {
                "provider_repo": "warehouse",
                "provider_file": "app.py",
                "consumer_repo": "orders",
                "consumer_file": "app.py",
                "contract_id": "http::POST::/release",
                "contract_type": "http",
                "match_type": "exact",
            }
        ],
    }


class ProviderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.out = Path(temp.name)
        self.root = self.out / "src"
        for name in ("orders", "warehouse"):
            (self.root / name).mkdir(parents=True)
        (self.root / "orders/app.py").write_text(
            'def submit():\n    requests.post("https://queue.example/orders")\n'
        )
        self.target = self.root / "warehouse/app.py"
        self.target.write_text('def release():\n    requests.post("https://wms.example/release")\n')
        self.manifest = self.root / "orders/rules.depvoyage.jsonl"
        self.rule = {
            "source": WMS,
            "relation": "blocks",
            "target": CAP,
            "conditions": ["paid"],
            "reference": "Policy 7",
        }
        self.path = self.out / "demo.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.rules()

    def rules(self, *policies):
        rows = [{"source": CAP, "relation": "implements", "target": CALLER}]
        self.manifest.write_text("".join(json.dumps(r) + "\n" for r in rows))
        extra = self.root / "warehouse/policy.depvoyage.jsonl"
        extra.write_text("".join(json.dumps(r) + "\n" for r in policies))
        return engine.index(self.db, self.root)

    def load(self, provider="graphify", doc=None, attest=True):
        export = self.out / "export.json"
        if doc is None:
            doc = graphify() if provider == "graphify" else repowise()
        export.write_text(json.dumps(doc))
        return providers.ingest(self.db, provider, export, attest=attest)

    def test_preview_replace_and_remove_generation(self):
        from depvoyage.providers.store import remove_export

        export = self.out / "export.json"
        export.write_text(json.dumps(graphify()))
        plan = providers.ingest(self.db, "graphify", export, attest=True, preview=True)
        self.assertEqual(plan["added"], 1)
        self.assertFalse(providers.health(self.db))
        providers.ingest(self.db, "graphify", export, attest=True, expected=plan["artifact"])
        with self.assertRaisesRegex(ValueError, "provider changed"):
            providers.ingest(self.db, "graphify", export, attest=True, generation=plan["generation"])
        export.write_text(json.dumps({**graphify(), "nodes": []}))
        with self.assertRaisesRegex(ValueError, "changed since preview"):
            providers.ingest(self.db, "graphify", export, attest=True, expected=plan["artifact"])
        removal = providers.ingest(self.db, "graphify", export, attest=True, preview=True)
        self.assertEqual(removal["removed"], 1)
        self.assertEqual(providers.health(self.db)["graphify"]["active"], 1)
        with self.assertRaises(ValueError):
            remove_export(self.db, "graphify", removal["artifact"])
        self.assertEqual(remove_export(self.db, "graphify", plan["artifact"]), {"removed": 1})
        self.assertFalse(providers.health(self.db))
        self.assertEqual(self.load()["added"], 1)

    def test_locate_route_with_optional_links(self):
        self.load("repowise")
        native = graph.run(self.db, "locate_code", query="POST /release")["matches"]
        self.assertEqual([item["path"] for item in native], ["warehouse/app.py"])
        both = graph.run(self.db, "locate_code", query="POST /release", mode="combined")["matches"]
        self.assertEqual({item["path"] for item in both}, {"orders/app.py", "warehouse/app.py"})
        self.assertEqual(both[0]["sources"][0], "native")
        handlers = graph.run(
            self.db, "locate_code", query="POST /release", mode="combined", kind="implementations"
        )
        self.assertEqual([r["path"] for r in handlers["matches"]], ["warehouse/app.py"])
        self.assertTrue(all(e["relation"] == "handles" for e in handlers["matches"][0]["evidence"]))
        self.assertFalse(
            graph.run(self.db, "locate_code", query="POST /release", kind="publishers")["matches"]
        )

    def plan(self, **kwargs):
        return graph.run(self.db, "plan_business_change", requirement=QUESTION, **kwargs)

    def test_service_links_schema_and_communities(self):
        doc = repowise()
        doc["service_links"] = doc.pop("contract_links")
        doc["contracts"][0]["schema"] = {
            "request_fields": [{"name": "count", "type": "int", "required": True}]
        }
        self.assertEqual(self.load("repowise", doc)["added"], 3)
        details = [
            providers.evidence(self.db, k) for (k,) in self.db.execute("SELECT key FROM provider_links")
        ]
        self.assertTrue(any(e["reference"] == "service_links/0" for e in details))
        self.assertTrue(any(e["details"].get("request_fields") for e in details))
        g = graphify()
        g["nodes"][0]["community"] = 42
        self.load(doc=g)
        key = self.db.execute("SELECT key FROM provider_links WHERE provider='graphify'").fetchone()[0]
        self.assertIn(42, providers.evidence(self.db, key)["details"].values())
        graph.restrict(self.db, ["orders"])
        with self.assertRaises(ValueError):
            providers.evidence(self.db, key)

    def test_combined_and_native_modes(self):
        self.assertEqual(self.load()["added"], 1)
        self.assertEqual(self.load()["added"], 0)
        self.assertIn("warehouse/app.py", self.plan(depth=2)["affected_files"])
        self.assertEqual(self.load("repowise")["added"], 3)
        self.assertNotIn(WMS, self.plan(mode="native")["unknowns"])
        for mode in ("native+graphify", "native+repowise", "combined"):
            self.assertIn(WMS, self.plan(mode=mode)["unknowns"])
        links = self.plan()["relationships"]
        self.assertTrue(any(e["relation"] == "contract_exact" for e in links))
        self.assertTrue(self.plan()["review_tasks"][0]["citations"])
        self.assertFalse(self.plan(mode="graphify")["matches"])
        self.assertTrue(
            graph.run(self.db, "explore_dependencies", query=CALLEE, direction="backward", mode="graphify")[
                "relationships"
            ]
        )
        self.assertFalse(
            graph.run(self.db, "explore_dependencies", query=CALLEE, direction="forward", mode="graphify")[
                "relationships"
            ]
        )

    def test_fails_closed_on_missing_or_wrong_revisions(self):
        with self.assertRaises(ValueError):
            self.load(attest=False)
        with self.db:
            self.db.execute("INSERT INTO revisions VALUES('orders/','abc')")
            self.db.execute("INSERT INTO revisions VALUES('warehouse/','def')")
        doc = repowise()
        doc["repo_provenance"] = {"orders": {"head": "abc"}, "warehouse": {"head": "def"}}
        self.load("repowise", doc, attest=False)
        doc["repo_provenance"]["warehouse"]["head"] = "bad"
        with self.assertRaises(ValueError):
            self.load("repowise", doc)
        self.assertEqual(providers.health(self.db)["repowise"]["active"], 3)
        with self.db:
            self.db.execute("UPDATE revisions SET head='changed' WHERE prefix='warehouse/'")
        self.assertEqual(providers.health(self.db)["repowise"]["stale"], 2)
        self.assertNotIn(WMS, self.plan()["unknowns"])

    def test_stale_and_removed_links(self):
        self.load()
        ref = next(providers.neighbors(self.db, CALLER, ["graphify"]))["key"]
        self.assertEqual(graph.run(self.db, "provider_evidence", key=ref)["peer"], "warehouse/app.py")
        self.target.write_text(self.target.read_text() + "# new\n")
        engine.index(self.db, self.root)
        self.assertEqual(providers.health(self.db)["graphify"]["stale"], 1)
        self.assertNotIn(WMS, self.plan()["unknowns"])
        with self.assertRaises(ValueError):
            self.load()
        with self.assertRaises(ValueError):
            graph.run(self.db, "provider_evidence", key=ref)
        self.assertEqual(self.load(doc={"nodes": [], "links": []})["removed"], 1)
        self.assertFalse(providers.health(self.db))

    def test_duplicate_and_malformed(self):
        doc = graphify()
        doc["links"] *= 2
        self.assertEqual(self.load(doc=doc)["duplicates"], 1)
        doc["links"].append({"bad": True})
        with self.assertRaises(ValueError):
            self.load(doc=doc)
        self.assertEqual(providers.health(self.db)["graphify"]["active"], 1)
        self.assertEqual(self.load(doc={**graphify(), "nodes": []})["skipped"], 1)

    def test_scope_covers_both_ends_and_evidence(self):
        self.rules(self.rule)
        self.load()
        self.load("repowise")
        refs = [
            f["key"]
            for f in self.plan()["evidence"]
            if "key" in f and f["relation"] in ("calls", "contract_exact")
        ]
        self.assertEqual(len(refs), 2)
        graph.restrict(self.db, ["orders"])
        for key in refs:
            with self.assertRaises(ValueError):
                providers.evidence(self.db, key)
        self.assertNotIn("warehouse", str(self.plan(conditions=["paid"])))
        self.assertFalse(providers.search(self.db, ["warehouse"], ["graphify", "repowise"]))
        self.assertNotIn("graphify", providers.health(self.db))
        with self.assertRaises(ValueError):
            self.load()

    def test_policy_conditions_expiration_and_conflict(self):
        self.load()
        self.rules(self.rule)
        self.assertIn(WMS, self.plan()["unknowns"])
        self.assertEqual(self.plan(conditions=["paid"])["assessment"], "blocked")
        self.rules(self.rule, dict(self.rule, relation="supports"))
        self.assertEqual(self.plan(conditions=["paid"])["blockers"][0]["status"], "conflict")
        self.rules(dict(self.rule, expires="2000-01-01"))
        self.assertIn(WMS, self.plan(conditions=["paid"])["expired"])
        self.assertIn(WMS, self.plan(conditions=["paid"])["unknowns"])
        self.assertTrue(self.rules(dict(self.rule, conditionz=["paid"]))["errors"])
        self.assertFalse(self.plan(conditions=["paid"])["blockers"])
        self.assertFalse(graph.run(self.db, "plan_business_change", requirement="order")["matches"])

    def test_native_dedup(self):
        self.rules(self.rule)
        self.manifest.write_text(
            self.manifest.read_text()
            + json.dumps({"source": CALLER, "relation": "implements", "target": CALLEE})
            + "\n"
        )
        engine.index(self.db, self.root)
        self.load()
        self.assertEqual(self.plan(mode="native", conditions=["paid"])["assessment"], "blocked")
        doc = graphify()
        doc["links"] *= 2
        self.load(doc=doc)
        self.assertEqual(len([f for f in self.plan()["relationships"] if f["relation"] == "calls"]), 1)

    def test_invalid_arguments_and_bounds(self):
        self.load()
        for args in (
            {"conditions": "paid"},
            {"conditions": [[]]},
            {"mode": "all"},
            {"capability": "capability:absent"},
        ):
            with self.assertRaises(ValueError):
                self.plan(**args)
        self.assertTrue(self.plan(depth=1)["truncated"])
        self.assertNotIn(WMS, self.plan(depth=1)["unknowns"])

    def test_report_is_inert(self):
        self.load()
        payload = "</script><script>alert(123)</script>"
        page = dashboard.report(self.db, QUESTION + payload, [])
        self.assertNotIn(payload, page)
        self.assertIn("\\u003c/script", page)
        self.assertIn("warehouse/app.py", page)

    def test_new_tools_over_stdio(self):
        self.load()
        ref = next(providers.neighbors(self.db, CALLER, ["graphify"]))["key"]
        calls = [
            ("provider_status", {}),
            ("explore_dependencies", {"query": CALLER}),
            ("provider_evidence", {"key": ref}),
            ("plan_business_change", {"requirement": QUESTION, "conditions": ["paid"]}),
        ]
        requests = [
            {"jsonrpc": "2.0", "method": "tools/call", "id": i, "params": {"name": n, "arguments": a}}
            for i, (n, a) in enumerate(calls)
        ]
        raw = subprocess.check_output(
            [sys.executable, "-m", "depvoyage", "--db", str(self.path), "serve"],
            input="".join(json.dumps(r) + "\n" for r in requests),
            text=True,
        )
        results = [json.loads(json.loads(line)["result"]["content"][0]["text"]) for line in raw.splitlines()]
        self.assertEqual(results[0]["exports"]["graphify"]["active"], 1)
        self.assertTrue(results[1]["relationships"])
        self.assertEqual(results[2]["peer"], "warehouse/app.py")
        self.assertIn(WMS, results[3]["unknowns"])

    def test_catalog_alias_and_version(self):
        from depvoyage.providers.catalog import convert

        folder = Path(__file__).resolve().parents[1] / "examples/catalog"
        mapping, tickets, pages, entities = [
            json.loads((folder / (key + ".json")).read_text())
            for key in ("mapping", "jira", "confluence", "backstage")
        ]
        mapping["capabilities"][0]["entry"] = CALLER
        mapping["capabilities"][0]["policies"][0]["expires"] = "2999-01-01"
        self.manifest.write_text(convert(mapping, tickets, pages, entities))
        self.assertFalse(engine.index(self.db, self.root)["errors"])
        self.load()
        api = providers.KnowledgeProvider(self.db)
        self.assertFalse(api.impact("ORD-43")["matches"])
        plan = api.impact("ORD-42", conditions=["paid", "before_dispatch"])
        self.assertEqual(plan["blockers"][0]["status"], "blocked")
        self.assertEqual(plan["owners"][0]["owner"], "team:logistics")
        self.assertIn("Jira ORD-42", api.evidence(plan["evidence"][0])["untrusted_excerpt"])
        pages[0]["version"]["number"] += 1
        self.assertRaises(ValueError, convert, mapping, tickets, pages, entities)

    def test_field_simulation(self):
        self.rules({"source": "field:units", "relation": "requires", "target": "type:integer"})
        result = self.plan(field="field:units", new_type="string")
        self.assertTrue(result["field_simulation"]["potential_conflicts"])
        self.assertEqual(result["assessment"], "blocked")
        with self.assertRaises(ValueError):
            self.plan(field="field:units")

    def test_candidate_is_exploration_only(self):
        doc = repowise()
        doc["contract_links"][0]["match_type"] = "candidate"
        self.load("repowise", doc)
        self.assertNotIn(WMS, self.plan()["unknowns"])
        links = providers.KnowledgeProvider(self.db).search(CALLER)["relationships"]
        self.assertTrue(any(e["relation"] == "contract_candidate" for e in links))

    def test_call_labels_merge_without_losing_compiler_evidence(self):
        self.load()
        with self.db:
            self.db.execute(
                "INSERT INTO edges VALUES(?,?,?,?,?)", ("orders/app.py", CALLER, "py_calls", CALLEE, 2)
            )
        result = graph.run(self.db, "explore_dependencies", query=CALLER, direction="forward", depth=1)
        calls = [e for e in result["relationships"] if e["target"] == CALLEE]
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0]["relation"], "calls")
        citations = [result["evidence"][i] for i in calls[0]["citations"]]
        self.assertCountEqual([f["relation"] for f in citations], ["py_calls", "calls"])
        self.assertCountEqual([f["provider"] for f in citations], ["native", "graphify"])
