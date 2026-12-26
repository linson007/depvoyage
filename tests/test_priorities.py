import importlib.util
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from benchmarks import (
    benchmark_capacity,
    benchmark_followup,
    benchmark_incidents,
    benchmark_rank,
    benchmark_shadow,
)
from depvoyage import behavior, engine, graph, java_context, review, views
from tests.support import AVAILABLE, BASE, TRACE, WMS


class Priorities(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, name, text):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def commit(self, folder):
        repo = self.root / folder

        def git(*args):
            return (
                subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(repo),
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=test@example.org",
                        "-c",
                        "commit.gpgSign=false",
                        *args,
                    ]
                )
                .decode()
                .strip()
            )

        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "test")
        return git("rev-parse", "HEAD")

    def test_templates(self):
        def record(path, verb="GET", declared=False):
            base = dict(source="service:shop", method=verb, target="url:https://orders/" + path)
            if declared:
                return dict(base, relation="declared_call")
            return dict(
                base, relation="observed_call", environment="prod", observed_at="2026-01-01T00:00:00Z"
            )

        rows = [
            record("buy/{id}", declared=True),
            record("buy/1"),
            record("buy/2"),
            record("buy/1", "POST"),
            record("buy/2/more"),
        ]

        def pairs():
            self.write("a/data.depvoyage.jsonl", "\n".join(map(json.dumps, rows)))
            self.assertFalse(engine.index(self.db, self.root)["errors"])
            return graph.run(self.db, "reconcile", node="service:shop")["pairs"]

        result = pairs()
        self.assertEqual(len(result), 3)
        report = graph.run(self.db, "locate_code", query="service:shop", task="incident")
        self.assertEqual(report["strategy"], "reconcile")
        self.assertEqual(len(next(r for r in result if r.get("route_match"))["citations"]), 3)
        rows.append(record("{type}/1", declared=True))
        self.assertEqual(len(pairs()), 5)
        rows.clear()
        rows.append(record("buy/1"))
        self.assertEqual(pairs()[0]["signals"], ["observed"])

    @unittest.skipUnless(importlib.util.find_spec("tree_sitter_java"), "requires Java parser")
    def test_scip_calls(self):
        source = "class Client { void run() {\n  Api.buy();\n  Runnable ref = Api::buy;\n} }"
        self.write("shop/Client.java", source)
        self.write("orders/Api.java", "class Api { static void buy() {} }")
        a, b = self.commit("shop"), self.commit("orders")
        self.assertFalse(engine.index(self.db, self.root, True, code=True)["errors"])
        caller = "java maven acme:shop 1 Client#run()."
        target = "java maven acme:orders 1 Api#buy()."

        def ingest(path, symbols, sha, replace=False):
            prefix, rel = path.split("/")
            doc = {
                "relativePath": rel,
                "occurrences": [dict(symbol=s, range=[l, c, c + 3], symbolRoles=r) for s, l, c, r in symbols],
            }
            java_context.ingest(self.db, {"documents": [doc]}, prefix + "/", sha, replace=replace)

        ingest("orders/Api.java", [(target, 0, 24, 1)], b)
        ingest(
            "shop/Client.java",
            [(caller, 0, source.index("run"), 1), (target, 1, 6, 0), (target, 2, 22, 0)],
            a,
        )

        def callers():
            return graph.run(self.db, "references", node="scip:" + target, kind="callers")["evidence"]

        self.assertEqual([(e["source"], e["line"]) for e in callers()], [("scip:" + caller, 2)])
        self.assertTrue(
            graph.run(
                self.db,
                "find_path",
                node="scip:" + caller,
                end="scip-file:orders/Api.java",
                direction="forward",
            )["path_found"]
        )
        with closing(sqlite3.connect(":memory:")) as restricted:
            self.db.backup(restricted)
            graph.restrict(restricted, ["orders"])
            self.assertFalse(
                graph.run(restricted, "references", node="scip:" + target, kind="callers")["evidence"]
            )
        ingest("shop/Client.java", [(caller, 0, source.index("run"), 1), (target, 2, 22, 0)], a, True)
        self.assertFalse(callers())
        self.write("shop/Client.java", source + "\n")
        self.commit("shop")
        engine.index(self.db, self.root, True, code=True)
        self.assertFalse(graph.run(self.db, "references", node="scip:" + caller)["evidence"])

    def test_regions_and_review(self):
        original = (
            "def buy(amount, limit):\n    if amount > limit:\n        return False\n\ndef sell():\n    pass\n"
        )
        path = self.write("shop/order.py", original)
        engine.index(self.db, self.root, code=True, region_chunks=True)
        self.assertIn((5,), list(self.db.execute("SELECT start FROM chunks")))
        digest = self.db.execute("SELECT digest FROM files").fetchone()[0]
        self.assertEqual(
            graph.run(self.db, "file_at", path="shop/order.py", revision_id=digest)["untrusted_lines"],
            original.split("\n"),
        )
        path.write_text("\n" + original.replace(" > ", " < "))
        with closing(sqlite3.connect(":memory:")) as head:
            engine.index(head, self.root, code=True, region_chunks=True)
            result = review.compare(self.db, head, guards=True)
            row = next(r for r in result["candidates"] if r["category"] == "changed_guard")
            self.assertEqual((row["base_line"], row["line"]), (2, 3))
        self.db.rollback()
        engine.index(self.db, self.root, code=True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM chunks").fetchone()[0], 1)
        pr = self.write(
            "pr.json",
            json.dumps(
                {
                    "pull_request": {"title": "Buy", "body": "Limit"},
                    "tickets": [{"acceptance_criteria": "reject excess"}],
                }
            ),
        )
        self.assertEqual(behavior.intent(pr), "Buy\nLimit\nreject excess")

    def test_review_ignores_text_and_duplicate_guards(self):
        source = '"""\nif a > b:\n"""\nif a > b:\n    pass\nif a > b:\n    pass\n'
        path = self.write("x.py", source)
        engine.index(self.db, self.root, code=True)
        self.assertEqual(sum(map(len, behavior.guards(self.db, "x.py").values())), 2)
        path.write_text(source.replace(">", "<"))
        with closing(sqlite3.connect(":memory:")) as head:
            engine.index(head, self.root, code=True)
            self.assertEqual(review.compare(self.db, head, guards=True)["candidates"], [])

    def test_guided_review(self):
        self.write("shop/api.py", 'def send(): broker.publish("orders", 1)')
        self.write("service/api.py", '@broker.subscriber("orders")\ndef consume(): pass')
        engine.index(self.db, self.root, code=True)
        action = {"action": "guided", "query": "topic:orders", "task": "review"}
        locations = benchmark_shadow.locate(self.db, action, "guided", [])
        self.assertEqual([r["path"] for r in locations], ["service/api.py"])
        request = {
            "jsonrpc": "2.0",
            "method": "tools/call",
            "params": {"name": "locate_code", "arguments": {"query": "x", "task": "unknown"}},
        }
        self.assertIsNone(engine.dispatch(self.db, request))
        self.assertTrue(engine.dispatch(self.db, dict(request, id=1))["result"]["isError"])

    def test_scoped(self):
        self.write("a/x.py", "rare = 1\n")
        self.write("b/private.py", "rare = secret\n")
        engine.index(self.db, self.root, code=True)
        graph.restrict(self.db, ["a"])
        result = graph.run(self.db, "search_code", query="rare")
        self.assertEqual(result["strategy"], "scoped_bm25")
        self.assertEqual([r["path"] for r in result["matches"]], ["a/x.py"])
        self.assertFalse(graph.run(self.db, "search_code", query="secret")["matches"])
        with self.assertRaises(ValueError):
            graph.run(self.db, "locate_code", query="rare", task="bad")

    def test_views_and_controls(self):
        self.write("warehouse/app.py", "x=1")
        version = self.commit("warehouse")
        artifact = self.root / "pinned.sqlite"
        quiet = "e" * 32
        rows = [
            BASE,
            dict(WMS, http_status=504, revision=version),
            dict(BASE, trace=quiet, error=False, service="warehouse", revision=version),
        ]

        def update():
            data = "".join(json.dumps(r) + "\n" for r in rows).encode()
            engine.store_file(db, engine.INCIDENTS, data, "a" * 64)

        with closing(sqlite3.connect(artifact)) as db:
            self.assertFalse(engine.index(db, self.root, True, runtime_update=update)["errors"])
        workload = [{"tool": "index_status"}]
        self.assertEqual(benchmark_capacity.probe(artifact, workload, 1, None)["verified"], 1)
        entry = {
            "db": artifact.name,
            "pins": {"warehouse/": version},
            "environment": "prod",
            "services": {"warehouse": "warehouse/"},
        }
        catalog = self.write("views.json", json.dumps({"blue": entry}))
        args = [sys.executable, "-m", "depvoyage", "--views", str(catalog)]
        response = json.loads(
            subprocess.check_output(
                args + ["--trace-service", "warehouse", "diagnose_incident", TRACE, "prod"]
            )
        )
        self.assertEqual(response["analysis"]["status"], "likely")
        guided = json.loads(
            subprocess.check_output(
                args + ["--trace-service", "warehouse", "explain_root_cause", TRACE, "prod"]
            )
        )
        self.assertEqual(guided["primary"]["revision"], version)
        request = {"id": 1, "jsonrpc": "2.0", "method": "tools/call", "params": {"name": "index_status"}}
        output = subprocess.check_output(
            args + ["--view", "blue", "serve"], input=(json.dumps(request) + "\n").encode()
        )
        self.assertIn(version, output.decode())
        labels = [
            dict(
                id="bad",
                trace=TRACE,
                service="warehouse",
                prefix="warehouse/",
                cause="timeout",
                status="likely",
                environment="prod",
                view="blue",
            ),
            dict(
                id="quiet",
                trace=quiet,
                cause=None,
                status="no_observed_failure",
                environment="prod",
                view="blue",
            ),
        ]
        self.assertFalse(benchmark_incidents.deployed(catalog, labels)["failures"])
        both = [dict(r, service="warehouse", pair="same-release", prefix="warehouse/") for r in labels]
        self.assertFalse(benchmark_incidents.deployed(catalog, both, paired_quiet=True)["failures"])
        with self.assertRaisesRegex(ValueError, "Pair one"):
            benchmark_incidents.deployed(catalog, [both[0], dict(both[1], view="other")], paired_quiet=True)
        with self.assertRaisesRegex(ValueError, "version"):
            benchmark_incidents.deployed(catalog, [dict(r, prefix="other/") for r in both], paired_quiet=True)
        with self.assertRaises(ValueError):
            benchmark_incidents.deployed(catalog, labels[:1])
        catalog.write_text(json.dumps({"blue": entry, "green": entry}))
        with self.assertRaises(ValueError):
            views.select(catalog, None, "warehouse", TRACE, "prod", None)
        with self.assertRaises(ValueError):
            views.select(catalog, None, "warehouse", TRACE, "prod", ["warehouse"])

    def test_outcomes(self):
        run = {"comments": [{"id": "1", "category": "removed_route"}]}
        labels = [{"id": "1", "resolved": False, "useful": True}]
        self.assertTrue(benchmark_followup.outcome_events(run, labels)[0]["useful"])
        self.assertFalse(run["comments"][0]["resolved"])
        with self.assertRaises(ValueError):
            benchmark_followup.outcome_events(run, labels * 2)
        self.assertEqual(benchmark_capacity.assess({"edit_ms": 20}, {"edit_ms": 10}), ["edit_ms"])

    @unittest.skipUnless(AVAILABLE, "needs local model")
    def test_rank(self):
        cases = []
        for name in ("buy", "sell", "return_item"):
            self.write(f"a/{name}.py", f"def {name}(): pass")
            cases.append({"query": name, "gold_files": [f"a/{name}.py"]})
        engine.index(self.db, self.root, code=True, embeddings=True)
        graph.restrict(self.db, ["a"])
        result = benchmark_rank.experiment(self.db, cases)
        self.assertEqual(result["chunks"], 3)
        self.assertEqual(result["eligible_positive_queries"], 3)
