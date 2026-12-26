"""All integrations use private local fixtures. No deployment, credentials or hosted LLM required."""

import json
import os
import sqlite3
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest.mock import patch

from benchmarks import benchmark_followup, benchmark_incidents, benchmark_regressions, benchmark_shadow
from depvoyage import (
    compatibility,
    connections,
    engine,
    grading,
    graph,
    java_context,
    releases,
    review,
    scip,
    snapshots,
    sync,
)


def deployment(sha, repo="orders", namespace="staging"):
    return {
        "metadata": {"namespace": namespace, "generation": 8},
        "spec": {
            "replicas": 2,
            "template": {
                "metadata": {"annotations": {"depvoyage.io/checkout": repo, "depvoyage.io/revision": sha}}
            },
        },
        "status": {
            "observedGeneration": 8,
            "availableReplicas": 2,
            "updatedReplicas": 2,
            "readyReplicas": 2,
            "replicas": 2,
        },
    }


class Operations(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "orders"
        self.repo.mkdir()
        self.git("init", "-q")
        self.api = self.repo / "api.py"
        self.api.write_text('@app.get("/orders")\ndef orders(): return []')
        self.first = self.commit()
        self.old = self.root / "base.sqlite"
        self.new = self.root / "head.sqlite"
        with engine.index_target(self.old) as db:
            engine.index(db, self.repo, True, code=True)
        self.api.write_text('@app.get("/new")\ndef orders(): return []')
        self.second = self.commit()

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(self.repo),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=t@example.invalid",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            text=True,
        ).strip()

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "change")
        return self.git("rev-parse", "HEAD")

    def test_exact_route_refresh(self):
        with engine.index_target(self.old) as db:

            def paths(q):
                return [r["path"] for r in graph.run(db, "locate_code", query=q)["matches"]]

            self.assertEqual(paths("Where is GET /orders?"), ["api.py"])
            self.assertEqual(paths("POST /orders"), [])
            self.api.write_text('@app.get("/orders/{id}")\ndef orders(id): return id')
            self.commit()
            engine.index(db, self.repo, True, code=True)
            self.assertEqual(paths("GET /orders"), [])
            self.assertEqual(paths("GET /orders/{orderId}"), ["api.py"])

    def test_followup_reproduction_and_line_churn(self):
        item = {
            "category": "changed_type",
            "path": "api.py",
            "line": 1,
            "side": "head",
            "source": "source",
            "relation": "type",
            "target": "target",
        }
        original = {
            "base_revisions": {"": self.first},
            "head_revisions": {"": self.first},
            "grader_digest": "settings",
            "parse_errors": [],
            "shadow": {"grades": [], "skipped": 0},
            "suggestions": [{"candidate": item}],
        }
        final = {**original, "head_revisions": {"": self.second}, "verified": []}
        run = benchmark_followup.score(original, [final] * 5, self.repo)
        self.assertTrue(run["comments"][0]["addressed"])
        self.assertTrue(run["comments"][0]["outdated"])
        run = benchmark_followup.score(original, [final] * 4 + [{**final, "verified": [{**item, "line": 9}]}])
        self.assertFalse(run["comments"][0]["addressed"])
        with self.assertRaises(ValueError):
            benchmark_followup.score(original, [final] * 4 + [{**final, "grader_digest": "new settings"}])
        for skipped in ("unchanged", "unavailable"):
            scope = {"unavailable": [], "unchanged": [], skipped: [0]}
            with self.assertRaisesRegex(ValueError, "changed-line"):
                benchmark_followup.score(original, [dict(final, candidates=[item], line_scope=scope)] * 5)

    def test_history_trace_and_clean_control(self):
        self.api.write_text('@app.get("/orders")\ndef orders(): return []')
        fix = self.commit()
        self.api.write_text(self.api.read_text() + "\n# comment")
        clean = self.commit()
        out = benchmark_regressions.trace(self.repo, fix)
        self.assertEqual(out["touched"][0]["suspected_commits"], {self.second: 1})
        pairs = [
            {
                "fix": fix,
                "introduced": self.second,
                "clean": clean,
                "expected": [{"path": "api.py", "category": "removed_route"}],
            }
        ]
        result = benchmark_regressions.replay(self.repo, pairs, 0)
        self.assertEqual((result["precision"], result["recall"], result["clean_false_alarms"]), (1, 1, 0))
        with self.assertRaises(ValueError):
            benchmark_regressions.replay(self.repo, pairs, 2**48)

    def test_deployed_incident_labels(self):
        from tests.support import BASE, TRACE, WMS

        with tempfile.TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
            root = Path(directory)
            quiet = "e" * 32
            rows = [BASE, dict(WMS, http_status=504), dict(BASE, trace=quiet, error=False)]
            (root / "saved.incident.jsonl").write_text("".join(json.dumps(r) + "\n" for r in rows))
            self.assertFalse(engine.index(db, root)["errors"])
            labels = [
                {
                    "id": "timeout",
                    "environment": "prod",
                    "trace": TRACE,
                    "service": WMS["service"],
                    "status": "likely",
                    "cause": "timeout",
                },
                {
                    "id": "quiet",
                    "environment": "prod",
                    "trace": quiet,
                    "status": "no_observed_failure",
                    "cause": None,
                },
            ]
            result = benchmark_incidents.replay(db, labels)
            self.assertEqual(result["failures"], [])
            self.assertEqual(result["correct_abstentions"], 1)
            db.rollback()
            paired = [dict(r, service="warehouse", pair="timeout") for r in labels]
            with self.assertRaisesRegex(ValueError, "Incomplete or mixed service versions"):
                benchmark_incidents.replay(db, paired, paired_quiet=True)
            db.rollback()
            with self.assertRaisesRegex(ValueError, "distinct"):
                benchmark_incidents.replay(db, [labels[0], dict(labels[1], trace=TRACE.upper())])

    def test_cross_version_scip_lookup(self):
        query = "semanticdb maven maven/shop/api 2.0 shop/Orders#"
        earlier = query.replace("2.0", "1.0")
        symbols = [earlier, query, query + "list().", query.replace("/api ", "/billing ")]
        doc = {
            "relativePath": "api.py",
            "occurrences": [{"symbol": name, "range": [0, 0, 1]} for name in symbols],
        }
        with engine.index_target(self.old) as db:
            java_context.ingest(db, {"documents": [doc]}, "", self.first)
            self.assertEqual(len(graph.run(db, "symbol_occurrences", symbol=query)["matches"]), 1)
            hits = graph.run(db, "symbol_occurrences", symbol=query, versions="all")["matches"]
            self.assertEqual([(h["symbol"], h["exact"]) for h in hits], [(earlier, False), (query, True)])

    def test_binary_scip_coordinates_and_expiry(self):
        try:
            import google.protobuf
        except ImportError:
            self.skipTest("requires protobuf")
        self.assertTrue(google.protobuf)
        artifact = self.root / "index.scip"
        index = scip.index_type()()
        doc = index.documents.add(relative_path="api.py")
        doc.occurrences.add(symbol="impl", symbol_roles=1).single_line_range.CopyFrom(
            type(doc.occurrences[0].single_line_range)(line=1, start_character=4, end_character=10)
        )
        doc.symbols.add(symbol="impl").relationships.add(symbol="parent", is_implementation=True)
        doc.occurrences.add(symbol="parent", range=[0, 1, 2])
        artifact.write_bytes(index.SerializeToString())
        with engine.index_target(self.old) as db:
            self.assertEqual(java_context.ingest(db, scip.read(artifact), "", self.first), 3)
            rows = java_context.symbol_occurrences(db, "parent")["matches"]
            self.assertEqual(
                [(r["role"], r["line"], r["column_zero_based"]) for r in rows],
                [("implementation", 2, 4), ("reference", 1, 1)],
            )
            engine.index(db, self.repo, True, code=True)
            self.assertEqual(java_context.symbol_occurrences(db, "parent")["matches"], [])

    def test_wal_fallback_includes_uncheckpointed_writes(self):
        with closing(sqlite3.connect(self.old)) as writer:
            writer.execute("PRAGMA journal_mode=WAL")
            writer.execute("INSERT INTO metadata VALUES('fresh','1')")
            writer.commit()
            with self.assertRaises(ValueError):
                snapshots.seed(self.old, self.new, True)
            self.assertFalse(self.new.exists())
            self.assertEqual(snapshots.seed(self.old, self.new), "backup")
            with closing(review.reader(self.new)) as copy:
                self.assertEqual(
                    copy.execute("SELECT value FROM metadata WHERE key='fresh'").fetchone(), ("1",)
                )

    def test_unavailable_clone_and_new_view(self):
        with patch.object(snapshots, "clone", side_effect=OSError):
            with self.assertRaises(ValueError), engine.index_target(self.new, self.old, require_clone=True):
                self.fail("Should reject")
            self.assertFalse(self.new.exists())
            report = {}
            with engine.index_target(self.new, self.old, report=report) as db:
                self.assertEqual(engine.index(db, self.repo, True, code=True)["reindexed"], 1)
            self.assertEqual(report, {"snapshot_method": "backup"})
        with closing(review.reader(self.old)) as before, closing(review.reader(self.new)) as after:
            self.assertEqual(review.compare(before, after)["candidates"][0]["target"], "route:GET /orders")

    def test_rollout_selection(self):
        doc = {"kind": "List", "items": [deployment(self.first), deployment(self.second, namespace="other")]}
        self.assertEqual(releases.deployment_pins(doc, "staging"), ["orders=" + self.first])
        other = deployment(self.second)
        other["spec"]["template"]["metadata"]["annotations"]["depvoyage.io/checkout"] = "other"
        other["status"]["readyReplicas"] = 0
        doc["items"].append(other)
        self.assertEqual(releases.deployment_pins(doc, "staging", ["orders"]), ["orders=" + self.first])
        with self.assertRaises(ValueError):
            releases.deployment_pins(doc, "staging", ["missing"])
        doc["items"].pop()
        doc["items"].append(deployment(self.second))
        with self.assertRaises(ValueError):
            releases.deployment_pins(doc, "staging")
        for key in (
            "observedGeneration",
            "updatedReplicas",
            "availableReplicas",
            "readyReplicas",
            "replicas",
            "terminatingReplicas",
        ):
            item = deployment(self.first)
            item["status"][key] = 1
            with self.assertRaises(ValueError):
                releases.deployment_pins({"kind": "DeploymentList", "items": [item]}, "staging")
        with patch.object(
            subprocess,
            "check_output",
            return_value=json.dumps({"kind": "List", "items": [deployment(self.first)]}).encode(),
        ) as kubectl:
            self.assertEqual(releases.discover("staging", context="ci"), ["orders=" + self.first])
            self.assertIn("--context=ci", kubectl.call_args.args[0])

    def test_refresh_uses_deployment_not_head(self):
        source = self.root / "deployments.json"
        with closing(sqlite3.connect(":memory:")) as db:
            for revision in (self.first, self.second):
                source.write_text(json.dumps({"kind": "List", "items": [deployment(revision)]}))
                pins = releases.discover("staging", source)
                sync.refresh(db, self.root, pins=pins)
                self.assertEqual(dict(db.execute("SELECT prefix,head FROM revisions")), {"orders/": revision})
            with self.assertRaises(ValueError):
                sync.refresh(db, self.root, pins=["other=" + self.first])
            self.assertEqual(db.execute("SELECT head FROM revisions").fetchone(), (self.second,))

    def test_registry_and_redirect(self):
        requests = []

        class MockRegistry(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                requests.append(
                    (
                        self.path,
                        json.loads(self.rfile.read(int(self.headers["Content-Length"]))),
                        self.headers.get("Authorization"),
                    )
                )
                self.send_response(200 if len(requests) == 1 else 307)
                self.send_header("Location", "/unexpected")
                self.end_headers()
                self.wfile.write(b'{"is_compatible":false}')

        server = HTTPServer(("127.0.0.1", 0), MockRegistry)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        url = "http://127.0.0.1:" + str(server.server_port)
        with patch.dict(os.environ, {"DEPVOYAGE_REGISTRY_AUTHORIZATION": "Bearer fixture"}):
            self.assertFalse(compatibility.registry_check(url, "x/y", "test.avsc", b"{}")["compatible"])
            with self.assertRaises(ValueError):
                compatibility.registry_check(url, "topic", "test.proto", b"message Item {}")
        self.assertEqual(
            requests[0],
            (
                "/compatibility/subjects/x%2Fy/versions",
                {"schemaType": "AVRO", "schema": "{}"},
                "Bearer fixture",
            ),
        )
        self.assertEqual(requests[1][1]["schemaType"], "PROTOBUF")
        self.assertEqual(len(requests), 2)
        with self.assertRaises(ValueError):
            connections.post("http://example.org", "/test", {})

    def test_registry_reads_only_selected_pinned_bytes(self):
        path = "order.avsc"
        document = b'{"name":"Order","type":"record","fields":[]}'
        (self.repo / path).write_bytes(document)
        self.commit()
        with engine.index_target(self.new, self.old) as db:
            engine.index(db, self.repo, True, code=True)
        (self.repo / path).write_text("private dirty bytes")
        options = {
            "root": self.repo,
            "registry": "https://example.invalid",
            "subjects": {path: "order-value"},
        }
        with (
            closing(review.reader(self.old)) as before,
            closing(review.reader(self.new)) as after,
            patch.object(connections, "post", return_value={"is_compatible": False}) as call,
        ):
            result = review.compare(before, after, live=options)
            self.assertEqual(result["incompatible"], [path])
            self.assertEqual(call.call_args.args[2]["schema"], document.decode())
            self.assertEqual(result["missing_compatibility_checks"], [])

    def test_springdoc_overlay_and_expiration(self):
        from tests.test_service_links import installed

        if not installed("yaml"):
            self.skipTest("YAML parser needed for OpenAPI")
        bundle = self.root / "generated.json"
        spec = {
            "openapi": "3.0.3",
            "info": {"title": "Orders", "version": "1"},
            "servers": [{"url": "https://orders.example"}],
            "paths": {
                "/orders": {"get": {"operationId": "orders", "responses": {"200": {"description": "OK"}}}}
            },
        }
        path = "@springdoc/orders/openapi.json"
        row = {"commit": self.first, "service": "orders", "spec": spec}
        bundle.write_text(json.dumps([row]))
        with engine.index_target(self.old) as db:
            engine.index(db, self.repo, True, code=True, pins=[self.first], generated=bundle)
            match = graph.run(db, "locate_code", query="GET /orders")["matches"]
            self.assertIn(path, [m["path"] for m in match])
            with self.assertRaises(ValueError):
                engine.index(db, self.repo, True, code=True, generated=bundle)
            self.assertEqual(db.execute("SELECT head FROM revisions").fetchone()[0], self.first)
        row["commit"] = self.second
        spec["paths"] = {}
        bundle.write_text(json.dumps([row]))
        with engine.index_target(self.new, self.old) as db:
            engine.index(db, self.repo, True, code=True, generated=bundle)
        with (
            closing(review.reader(self.old)) as base,
            closing(review.reader(self.new)) as head,
            patch.object(compatibility, "openapi_check", return_value={"compatible": False}) as check,
        ):
            report = review.compare(base, head, live={"root": self.repo, "oasdiff": self.api})
            self.assertEqual(report["incompatible"], [path])
            self.assertIn("/orders", json.loads(check.call_args.args[1])["paths"])
            self.assertFalse(json.loads(check.call_args.args[2])["paths"])
        with engine.index_target(self.new) as db:
            self.assertEqual(engine.index(db, self.repo, True, code=True)["removed"], 1)
            self.assertFalse(db.execute("SELECT * FROM spring_specs").fetchall())
            self.assertFalse(db.execute("SELECT * FROM edges WHERE path=?", (path,)).fetchall())

    def test_failed_oasdiff_is_not_compatible(self):
        with patch.object(
            subprocess, "run", return_value=subprocess.CompletedProcess([], 1, stdout=b"")
        ) as tool:
            with self.assertRaises(ValueError):
                compatibility.openapi_check(self.api, b"old", b"new")
            self.assertIn("--allow-external-refs=false", tool.call_args.args[0])

    def test_model_grading_and_feedback(self):
        with engine.index_target(self.new, self.old) as db:
            engine.index(db, self.repo, True, code=True)
        with closing(review.reader(self.old)) as before, closing(review.reader(self.new)) as after:
            rows = review.compare(before, after)["candidates"]
            rules = {"removed_route:.py": {"minimum": 0.8}}
            config = {
                "endpoint": "http://127.0.0.1:1234",
                "draft_model": "one",
                "grader_model": "two",
                "rules": rules,
            }
            with patch.object(
                grading,
                "complete",
                side_effect=[
                    ({"comment": "Check route"}, {}),
                    ({"verdict": "verified", "score": 0.95}, {}),
                    ValueError,
                ],
            ) as model:
                report = grading.score(before, after, rows * 2, config)
                self.assertNotIn("excerpt", model.call_args_list[0].args[3]["base"])
                self.assertEqual(report["grades"][1]["verdict"], "abstain")
                approved = review.grade(rows, {**config, **report})
                self.assertEqual(approved, rows)
                self.assertEqual(len(grading.select(report["grades"] * 2, approved)), 1)
            labels = [{"id": str(i), "rule": "removed_route:.py", "useful": False} for i in range(3)]
            config["rules"] = grading.feedback_rules(rules, labels, min_votes=3)
            with patch.object(grading, "complete") as model:
                self.assertEqual(grading.score(before, after, rows, config)["skipped"], 1)
                model.assert_not_called()

    def test_shadow_replay_hides_labels(self):
        case = {"id": "case", "task": "localize", "query": "orders", "gold_files": ["api.py"]}
        answers = [
            ({"action": "literal", "query": "orders"}, {"total_tokens": 18}),
            ({"action": "answer", "files": [1]}, {"total_tokens": 27}),
        ]
        with (
            closing(review.reader(self.old)) as db,
            patch.object(grading, "complete", side_effect=answers) as model,
        ):
            out = benchmark_shadow.replay(db, [case], ["literal"], "http://127.0.0.1", "test", 2, 0)
            self.assertTrue(out["runs"][0]["success"])
            self.assertEqual(out["runs"][0]["tokens"], 45)
            self.assertNotIn("gold", str(model.call_args_list[0].args[3]))
            with self.assertRaises(ValueError):
                benchmark_shadow.locate(db, {"action": "graph", "query": "orders"}, "literal", [])
