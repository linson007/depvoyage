"""Automatic routing should keep explicit misses separate from ranked suggestions."""

import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from benchmarks import benchmark_context, benchmark_git_context, benchmark_shadow
from depvoyage import engine, graph, semantic
from tests.support import AVAILABLE
from tests.test_hub import commit
from tests.test_service_links import installed


class AgentLocations(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        for folder in ("orders", "other"):
            self.put(folder + "/process.py", 'def refund():\n    requests.post("http://ledger/refunds")')

    def put(self, path, body):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)

    def locate(self, query, **args):
        return graph.run(self.db, "locate_code", query=query, task="auto", **args)

    def test_frames_scoped_to_indexed_source(self):
        engine.index(self.db, self.root, code=True)
        self.assertTrue(self.locate("process.py:2")["ambiguous"])
        self.assertTrue(self.locate("process.py:2", limit=1)["truncated"])
        graph.restrict(self.db, ["orders"])
        (self.root / "orders/process.py").write_text("short")
        for frame in (
            "process.py:2:4",
            "orders/process.py:2",
            'File "/tmp/build/orders/process.py", line 2, in refund',
        ):
            result = self.locate(frame)
            self.assertEqual(result["strategy"], "source_location")
            self.assertNotIn("/tmp/build", str(result))
            self.assertFalse(result["ambiguous"])
            self.assertEqual([(h["path"], h["line"]) for h in result["matches"]], [("orders/process.py", 2)])
        for miss in (
            "process.py:3",
            "process.py:0",
            "other/process.py:2",
            "../process.py:2",
            "other/process.py",
        ):
            self.assertFalse(self.locate(miss)["matches"], miss)
        self.assertEqual(self.locate("process.py")["matches"][0]["line"], 1)

    def test_prose_only_moves_to_a_unique_declaration(self):
        self.put(
            "orders/fees.py",
            "# refund charges here\n" + "\n" * 81 + "def refund_card(): pass\ndef refund_bank(): pass",
        )
        engine.index(self.db, self.root, code=True)
        found = self.locate("Where do we refund card charges?")
        hit = next(r for r in found["matches"] if r["path"] == "orders/fees.py")
        self.assertEqual((hit["symbol"], hit["line"]), ("refund_card", 83))
        self.assertGreater(hit["start"], 1)
        tie = self.locate("where do we refund charges?")
        self.assertNotIn("symbol", next(r for r in tie["matches"] if r["path"] == "orders/fees.py"))
        self.assertIn("matches", self.locate("x y"))

    def test_qualified_function_lookup_keeps_overloads_and_nearest_owner(self):
        source = """class Customer:
    def find(self, key): pass
    class Importer:
        def find(self, key): pass
class Employee:
    def find(self, key): pass
"""
        self.put("orders/names.py", source)
        self.put("other/names.py", source)
        engine.index(self.db, self.root, code=True)
        self.assertEqual(len(self.locate("Customer#find")["matches"]), 2)
        graph.restrict(self.db, ["orders"])
        members = self.locate("symbol:Customer", kind="functions")
        self.assertEqual([(h["symbol"], h["line"]) for h in members["matches"]], [("find", 2)])
        file_hits = self.locate("orders/names.py", kind="functions")
        self.assertEqual([h["line"] for h in file_hits["matches"]], [2, 4, 6])
        for query, line in (("Customer#find", 2), ("symbol:Importer.find()", 4), ("Employee.find", 6)):
            hits = self.locate(query, kind="functions")
            self.assertFalse(hits["truncated"])
            self.assertEqual([(h["path"], h["line"]) for h in hits["matches"]], [("orders/names.py", line)])
            self.assertNotIn("other/", str(hits))
        for miss in ("Absent#find", "symbol:Absent.find", "Customer#refund"):
            self.assertFalse(self.locate(miss, kind="functions")["matches"])
        self.assertEqual(graph.run(self.db, "find_symbol", symbol="Employee#find")["matches"][0]["line"], 6)

    def test_functions_preserve_multiple_sites_and_avoid_unrelated_siblings(self):
        path = "orders/payments.py"
        self.put(
            path,
            """def collect_payment():
    bus.publish("charged", record)
def send_receipt():
    bus.publish("charged", record)
def charged():
    bus.publish("cancelled", record)
""",
        )
        engine.index(self.db, self.root, code=True)
        found = self.locate("topic:charged", kind="functions")
        self.assertFalse(found["truncated"])
        self.assertEqual(
            [(m["symbol"], m["line"], m["matched_line"]) for m in found["matches"]],
            [("collect_payment", 1, 2), ("send_receipt", 3, 4)],
        )
        self.assertTrue(self.locate("topic:charged", kind="functions", limit=1)["truncated"])
        self.assertEqual(
            [m["symbol"] for m in self.locate(path + ":4", kind="functions")["matches"]], ["send_receipt"]
        )
        self.assertFalse(self.locate("GET /charged", kind="functions")["matches"])
        prose = self.locate("Where do we collect payment and send receipt?", kind="functions")
        self.assertEqual({m["symbol"] for m in prose["matches"]}, {"collect_payment", "send_receipt"})
        self.assertTrue(all(m["matched_terms"] for m in prose["matches"]))
        # Names alone would accept the wrong overload. Keep a distinct strict score.
        with self.db:
            case = dict(
                query=path + ":4",
                task="coding",
                gold_functions=[path + "::send_receipt"],
                gold_function_sites=[path + "::send_receipt@9"],
            )
            (r,) = benchmark_context.evaluate(
                list(benchmark_context.retrieve(self.db, [case], ["auto-functions"]))
            )
        self.assertEqual(r["functions@5"]["hits"], 1)
        self.assertEqual(r["function_sites@5"]["hits"], 0)
        with self.db, patch("benchmarks.benchmark_context.perf_counter", side_effect=(8.0, 8.125)):
            (timed,) = benchmark_context.retrieve(self.db, [case], ["auto"])
        self.assertEqual(timed["ranked_function_sites"], [path + "::send_receipt@3"])
        self.assertEqual(timed["latency_ms"], 125)

    def test_late_frame_does_not_truncate_at_the_first_200_methods(self):
        path = "orders/bulk.py"
        self.put(path, "\n".join(f"def f{i}(): pass" for i in range(260)))
        engine.index(self.db, self.root, code=True)
        result = self.locate(path + ":254", kind="functions")
        self.assertEqual(result["matches"][0]["symbol"], "f253")
        self.assertFalse(result["truncated"])

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_java"), "Java")
    def test_git_replay_parent_only_and_time_split(self):
        source = "src/main/java/billing/PrivateInvoice.java"
        self.put(source, "class PrivateInvoice {\n  int total(){ return 1; }\n}\n")
        old = commit(self.root, 1700000000)
        self.put(source, "class PrivateInvoice {\n  int total(){ return 2; }\n}\n")
        self.put("src/main/java/billing/NewCharge.java", "class NewCharge {}")
        current = commit(self.root, 1700000001)
        self.assertEqual(
            benchmark_git_context.history(self.root, current, 1, 1700000000), [(current, old, "x", [source])]
        )
        with self.assertRaisesRegex(ValueError, "eligible"):
            benchmark_git_context.history(self.root, current, 1, 1700000001)
        result = benchmark_git_context.measure(self.root, current, 1)
        self.assertNotIn("PrivateInvoice", str(result))
        self.assertEqual(result["parents_with_parse_errors"], 0)
        self.assertEqual([r["functions@5"]["total"] for r in result["retrieval"]], [1, 1, 1, 1])

    @unittest.skipUnless(installed("tree_sitter_java", "tree_sitter"), "Java")
    def test_jvm_frame_and_argument_evidence(self):
        path = "orders/src/main/java/shop/api/Routing.java"
        self.put(
            path,
            """package shop.api;
        class Routing {
          RestTemplate client;
          void go(){load("http://ledger");}
          private void load(String url){
            client.getForObject(url + "/users", String.class);
          }
          void send(boolean alt){
            client.getForObject(alt ? "http://orders/buy" : "http://orders/pay", String.class);
          }
        }""",
        )
        self.put("other/src/main/java/shop/ui/Routing.java", "// unrelated\n" * 12)
        engine.index(self.db, self.root, code=True)
        match = self.locate("    at shop.api.Routing$Inner.load(Routing.java:6)")
        self.assertEqual([(h["path"], h["line"]) for h in match["matches"]], [(path, 6)])
        self.assertFalse(self.locate("at shop.none.Routing.load(Routing.java:6)")["matches"])
        site = self.locate("GET /users")
        self.assertEqual(site["matches"][0]["evidence"][0]["argument_line"], 4)
        self.assertIn("no_visible_handler", site["gaps"])
        for route in ("GET /buy", "GET /pay"):
            self.assertTrue(self.locate(route)["matches"][0]["evidence"][0]["conditional"])

    def test_exact_queries_do_not_drift(self):
        self.put("orders/notes.py", '# denied "topic:refund" "GET /refunds" "refundOrder"')
        engine.index(self.db, self.root, code=True)
        self.assertEqual(self.locate("refund")["strategy"], "symbol")
        self.assertEqual(self.locate("refund()")["strategy"], "symbol")
        self.assertEqual(self.locate("requests.post")["strategy"], "literal")
        for query in (
            "symbol:refundOrder",
            "GET /refunds",
            "topic:refund",
            "topic:east/orders/other",
            "service:refund",
            "scip:refund",
            "POST /refunds_nothing",
        ):
            self.assertFalse(self.locate(query)["matches"], query)
        self.assertFalse(self.locate("POST /refunds")["truncated"])
        self.assertTrue(self.locate("POST /refunds", limit=1)["truncated"])
        self.assertEqual(self.locate("service:ledger")["strategy"], "reconcile")
        self.assertFalse(self.locate("POST /refunds", kind="implementations")["matches"])
        self.assertEqual(len(self.locate("POST /refunds", kind="consumers")["matches"]), 2)
        self.assertEqual(
            len(benchmark_shadow.locate(self.db, {"action": "auto", "query": "POST /refunds"}, "auto", [])), 2
        )

    def test_radius_and_query_caps(self):
        engine.index(self.db, self.root)
        node = "topic:orders"
        self.db.executemany(
            "INSERT INTO edges VALUES('orders/process.py',?,?,?,1)",
            [
                ("service:cart", "publishes", node),
                ("service:ledger", "consumes", node),
                ("service:ledger", "publishes", "topic:other"),
            ],
        )
        self.assertTrue(graph.run(self.db, "explore_dependencies", query=node, depth=1)["truncated"])
        self.assertFalse(graph.run(self.db, "references", node=node)["truncated"])
        for who, rel in (("Who publishes", "publishes"), ("Who consumes", "consumes")):
            hit = self.locate(who + " topic:orders?")["matches"][0]
            self.assertEqual(hit["evidence"][0]["relation"], rel)
        self.db.executemany(
            "INSERT INTO edges VALUES('orders/process.py',?,'publishes',?,1)",
            ((f"service:s{i}", node) for i in range(61)),
        )
        self.assertTrue(self.locate(node)["truncated"])
        self.assertTrue(graph.run(self.db, "references", node=node)["truncated"])

    def test_prose_with_and_without_semantic_runtime(self):
        engine.index(self.db, self.root, code=True)
        graph.restrict(self.db, ["orders"])
        query = "how to refund the ledger"
        result = self.locate(query)
        self.assertEqual([hit["path"] for hit in result["matches"]], ["orders/process.py"])
        self.assertIn("bm25", result["strategy"])
        self.db.execute("UPDATE main.chunks SET vector=x'00000000'")
        with patch.object(semantic, "model", side_effect=semantic.Unavailable("no model")):
            self.assertEqual(self.locate(query)["fallback"], "semantic_unavailable")
            with self.assertRaises(semantic.Unavailable):
                graph.run(self.db, "search_code", strategy="rerank", query=query)
        with patch.object(semantic, "model", side_effect=ValueError("checksum")):
            with self.assertRaisesRegex(ValueError, "checksum"):
                self.locate(query)

    @unittest.skipUnless(AVAILABLE, "Local embeddings")
    def test_batched_exact_scores_and_scoped_search(self):
        np, _, _ = semantic.model()
        engine.index(self.db, self.root, code=True, embeddings=True)
        graph.restrict(self.db, ["orders"])
        found = self.locate("where are refunds posted")
        self.assertIn("rerank", found["strategy"])
        self.assertEqual([hit["path"] for hit in found["matches"]], ["orders/process.py"])
        self.db.execute("CREATE TABLE vectors(id INTEGER, vector BLOB)")
        vectors = np.random.default_rng(23).normal(size=(2051, 384)).astype("<f4")
        self.db.executemany(
            "INSERT INTO vectors VALUES(?,?)", ((i, v.tobytes()) for i, v in enumerate(vectors))
        )
        rows = self.db.execute("SELECT * FROM vectors ORDER BY id")
        scores = [score for score, _ in semantic.scored(rows, vectors[0])]
        np.testing.assert_allclose(scores, vectors @ vectors[0], atol=0.0001)
        with self.assertRaisesRegex(ValueError, "Incompatible"):
            list(semantic.scored(self.db.execute("SELECT 1,x'00'"), vectors[0]))

    def test_unlabeled_and_incomplete_are_not_abstentions(self):
        rows = [
            {"gold_files": ["a"], "ranked_files": ["a", "b"]},
            {"ranked_files": []},
            {"gold_files": [], "ranked_files": []},
            {"gold_files": [], "ranked_files": [], "completed": False},
            {"gold_files": [], "ranked_files": [], "truncated": True},
        ]
        (report,) = benchmark_context.evaluate([dict(r, task="coding", system="auto") for r in rows])
        self.assertEqual(report["files@5"], {"hits": 1, "total": 1})
        self.assertEqual(report["files_abstentions"], {"hits": 1, "total": 3})
        self.assertEqual(report["exact_files@5"], {"hits": 1, "total": 4})
