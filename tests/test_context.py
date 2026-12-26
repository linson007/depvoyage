import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from benchmarks.benchmark_context import evaluate
from depvoyage import engine, git_sources, graph, java_context, review
from tests.support import AVAILABLE
from tests.test_service_links import installed


class ContextTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.app = self.write("a/app.py", 'def run():\n    requests.get("https://test.example/check")\n')

    def write(self, path, body):
        file = self.root / path
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(body)
        return file

    def git(self, *args):
        return (
            subprocess.check_output(
                [
                    "git",
                    "-C",
                    str(self.root),
                    "-c",
                    "user.name=Test",
                    "-c",
                    "user.email=t@test.invalid",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ]
            )
            .decode()
            .strip()
        )

    def commit(self):
        self.git("add", ".")
        self.git("commit", "-qm", "test")
        return self.git("rev-parse", "HEAD")

    def test_opt_in_scoped_source_and_dispatch(self):
        self.write("hidden/app.py", 'def hidden():\n    return "private"')
        engine.index(self.db, self.root)
        with self.assertRaises(ValueError):
            graph.run(self.db, "search_code", query="private")
        engine.index(self.db, self.root, code=True)
        graph.restrict(self.db, ["a"])
        self.app.unlink()
        for strategy in ("literal", "bm25"):
            self.assertEqual(
                graph.run(self.db, "search_code", query="private", strategy=strategy)["matches"], []
            )
        hit = graph.run(self.db, "find_symbol", symbol="run")["matches"][0]
        self.assertIn("python:a/app.py.run", hit["candidates"])
        args = {"path": hit["path"], "revision_id": hit["digest"]}
        self.assertIn("requests.get", str(graph.run(self.db, "file_at", **args)))
        self.assertFalse(graph.run(self.db, "find_symbol", symbol="hidden")["matches"])
        for bad in ({"count": True}, {"count": 26}, {"revision_id": "other"}, {"path": "hidden/app.py"}):
            msg = {
                "jsonrpc": "2.0",
                "method": "tools/call",
                "params": {"name": "file_at", "arguments": {**args, **bad}},
            }
            self.assertIsNone(engine.dispatch(self.db, msg))
            self.assertTrue(engine.dispatch(self.db, dict(msg, id=1))["result"]["isError"])

    @unittest.skipUnless(installed("re2"), "Install the regex extra")
    def test_regex_prefilter(self):
        engine.index(self.db, self.root, code=True)

        def find(q):
            return graph.run(self.db, "search_code", strategy="regex", query=q)["matches"]

        self.assertEqual(find("requests.*check")[0]["line"], 2)
        self.assertEqual(find("unrelated|run")[0]["line"], 1)
        self.assertEqual(find("^def run")[0]["line"], 1)
        with self.assertRaises(ValueError):
            find("[")

    @unittest.skipUnless(AVAILABLE, "Install local embeddings")
    def test_rerank_authorized_shortlist(self):
        self.write("b/other.py", "# requests get check")
        self.write("hidden/hidden.py", "# requests.get")
        engine.index(self.db, self.root, embeddings=True, code=True)
        graph.restrict(self.db, ["a", "b"])
        result = graph.run(self.db, "search_code", query="requests.get", strategy="rerank")
        self.assertEqual(result["matches"][0]["path"], "a/app.py")
        self.assertNotIn("hidden", str(result))

    def test_git_blob_reuse(self):
        self.write("b/app.py", self.app.read_text())
        self.git("init", "-q")
        head = self.commit()
        entries = git_sources.changes(self.root, None, head, engine.SKIP)
        blobs = dict(git_sources.blobs(self.root, entries))
        self.assertIs(blobs["a/app.py"], blobs["b/app.py"])
        self.assertEqual(engine.index(self.db, self.root, True)["reindexed"], 2)

    @unittest.skipUnless(installed("yaml"), "Spring configuration")
    def test_profile_file_override_and_removal(self):
        self.write("a/application.yml", "orders.topic: default\nother.topic: stable\n")
        self.write("a/application-prod.yml", "orders.topic: production")
        profile = self.write("a/application-qa.yaml", "orders.topic: sandbox")

        def values(git=False):
            engine.index(self.db, self.root, git, profile="qa")
            return set(self.db.execute("SELECT path,dst FROM edges WHERE rel='resolves_to'"))

        expected = {("a/application.yml", "topic:stable"), ("a/application-qa.yaml", "topic:sandbox")}
        self.assertEqual(values(), expected)
        self.git("init", "-q")
        self.commit()
        self.assertEqual(values(True), expected)
        profile.write_text("orders.topic: ${topic}-suffix")
        self.commit()
        self.assertEqual(
            values(True),
            {
                ("a/application.yml", "topic:stable"),
                ("a/application-qa.yaml", "unresolved:a/application-qa.yaml:1"),
            },
        )
        profile.unlink()
        self.commit()
        self.assertEqual(
            values(True), {("a/application.yml", "topic:stable"), ("a/application.yml", "topic:default")}
        )
        self.assertFalse(graph.run(self.db, "references", node="topic:sandbox")["relationships"])

    def test_literal_trigram_parity(self):
        self.app.write_text('def run():\n    return "café-v1"')
        engine.index(self.db, self.root, code=True)

        def search(q):
            return graph.run(self.db, "search_code", strategy="literal", query=q)["matches"]

        for q in ('"café-', 'afé-v1"', "v1", "a/app.py"):
            self.assertEqual(search(q)[0]["path"], "a/app.py")
        self.assertFalse(search("CAFÉ"))
        self.app.write_text('def run():\n    return "edited"')
        engine.index(self.db, self.root, code=True)
        self.assertFalse(search("café"))
        self.assertEqual(search("edited")[0]["line"], 2)
        if self.db.execute("SELECT 1 FROM sqlite_master WHERE name='code_trigrams'").fetchone():
            self.assertFalse(
                self.db.execute("SELECT rowid FROM code_trigrams WHERE code_trigrams MATCH 'café'").fetchall()
            )
            self.db.execute("DROP TABLE code_trigrams")
            self.assertEqual(search("edited")[0]["line"], 2)
            engine.index(self.db, self.root, code=True)
            self.assertEqual(search("edited")[0]["line"], 2)
        self.app.unlink()
        engine.index(self.db, self.root, code=True)
        self.assertFalse(search("edited"))

    def test_refresh_parity_and_source_reads(self):
        self.git("init", "-q")
        self.commit()
        engine.index(self.db, self.root, True, code=True)
        original = git_sources.blobs
        reads = []

        def counted(*args):
            for name, data in original(*args):
                if data is not None:
                    reads.append(name)
                yield name, data

        for action, expected in [
            (lambda: None, 0),
            (lambda: self.write("b/new.py", "note=1"), 1),
            (lambda: self.app.write_text("note=2"), 1),
            (lambda: self.app.rename(self.root / "a/new.py"), 1),
            (lambda: (self.root / "a/new.py").unlink(), 0),
        ]:
            action()
            if self.git("status", "--porcelain"):
                self.commit()
            reads.clear()
            with patch.object(git_sources, "blobs", counted):
                result = engine.index(self.db, self.root, True, code=True)
            self.assertEqual((len(reads), result["reindexed"]), (expected, expected))
            with closing(sqlite3.connect(":memory:")) as fresh:
                engine.index(fresh, self.root, True, code=True)
                for sql in (
                    "SELECT * FROM edges ORDER BY path,line,src,rel,dst",
                    "SELECT path,start,header,body FROM chunks JOIN code_search ON code_search.rowid=id ORDER BY path,start",
                ):
                    self.assertEqual(self.db.execute(sql).fetchall(), fresh.execute(sql).fetchall())
        engine.index(self.db, self.root, True)
        self.assertEqual(self.db.execute("SELECT count(*) FROM code_search").fetchone()[0], 0)

    def test_pins_and_scip(self):
        self.git("init", "-q")
        first = self.commit()
        self.app.write_text("new=1")
        second = self.commit()
        engine.index(self.db, self.root, True, pins=[first], code=True)
        self.assertEqual(self.git("rev-parse", "HEAD"), second)
        self.assertIn("run()", str(graph.run(self.db, "file_at", path="a/app.py", revision_id=first)))
        doc = {
            "documents": [
                {
                    "relativePath": "a/app.py",
                    "occurrences": [
                        {"range": [0, 4, 7], "symbolRoles": 1, "symbol": "global run"},
                        {"range": [0, 4, 7], "symbol": "local 1"},
                    ],
                }
            ]
        }
        self.assertEqual(java_context.ingest(self.db, doc, "", first), 1)
        self.assertEqual(
            graph.run(self.db, "symbol_occurrences", symbol="global run")["matches"][0]["role"], "definition"
        )
        with self.assertRaises(ValueError):
            engine.index(self.db, self.root, True, pins=["HEAD"], code=True)
        engine.index(self.db, self.root, True, pins=[second], code=True)
        self.assertFalse(graph.run(self.db, "symbol_occurrences", symbol="global run")["matches"])

    def test_maven(self):
        pom = "<project><groupId>org.demo</groupId><artifactId>api</artifactId><version>2</version></project>"
        self.write("api/pom.xml", pom)
        self.write(
            "a/pom.xml",
            pom.replace("api", "shop").replace(
                "</project>",
                "<dependencies><dependency>\n<groupId>org.demo</groupId><artifactId>api</artifactId><version>1</version></dependency></dependencies></project>",
            ),
        )
        self.git("init", "-q")
        self.commit()
        for git in (False, True):
            engine.index(self.db, self.root, git)
            path = graph.run(
                self.db, "find_path", node="file:a/pom.xml", end="file:api/pom.xml", direction="forward"
            )
            self.assertEqual([x["line"] for x in path["evidence"]], [2, 1])
        self.write("a/pom.xml", pom.replace("api", "other"))
        self.commit()
        engine.index(self.db, self.root, True)
        self.assertNotIn("depends_on", str(graph.run(self.db, "references", node="maven:org.demo:api")))

    @unittest.skipUnless(installed("tree_sitter_java", "tree_sitter", "yaml"), "Java and YAML")
    def test_spring_service_interfaces(self):
        self.write("a/src/main/resources/application.yml", "spring.application.name: cart")
        self.write(
            "a/src/main/java/Orders.java",
            '@FeignClient(name="orders") interface Orders { @GetMapping("/buy") String buy(); }',
        )
        self.write(
            "b/src/main/java/Server.java",
            '@RequestMapping("/buy") class Server { @GetMapping String buy(){return "ok";} }',
        )
        observed = {
            "source": "service:cart",
            "target": "url:https://orders/buy",
            "relation": "observed_call",
            "method": "GET",
            "environment": "qa",
            "observed_at": "2026-11-01T00:00:00Z",
        }
        self.write("ops/trace.depvoyage.jsonl", json.dumps(observed))
        self.assertFalse(engine.index(self.db, self.root)["errors"])

        def signals():
            return [
                row["signals"]
                for row in graph.run(self.db, "reconcile", node="service:cart")["pairs"]
                if row["method"] == "GET"
            ]

        self.assertEqual(signals(), [["observed", "static"]])

        def locations():
            return {row["path"] for row in graph.run(self.db, "locate_code", query="GET /buy")["matches"]}

        self.assertIn("b/src/main/java/Server.java", locations())
        graph.restrict(self.db, ["a"])
        self.assertEqual(locations(), {"a/src/main/java/Orders.java"})
        self.assertEqual(signals(), [["static"]])

    @unittest.skipUnless(installed("tree_sitter_java", "tree_sitter", "yaml"), "Java and YAML")
    def test_feign_profile(self):
        client = '@FeignClient(name="orders",path="/v1")\ninterface Client {\n @GetMapping("/buy") String buy();\n}'
        self.write("a/Client.java", client)
        self.write("a/Other.java", client.replace("FeignClient", "Other"))
        self.write(
            "b/src/main/java/Server.java",
            'class Server { @GetMapping("/v1/buy") String buy(){return "ok";} }',
        )
        self.write(
            "b/src/main/resources/application.yml",
            "spring:\n  application:\n    name: orders\norders.topic: first\n---\nspring.config.activate.on-profile: qa\norders.topic: second\n",
        )
        for profile, topic in ((None, "first"), ("qa", "second")):
            self.assertFalse(engine.index(self.db, self.root, profile=profile)["errors"])
            self.assertEqual(
                self.db.execute("SELECT dst FROM edges WHERE rel='resolves_to'").fetchall(),
                [("topic:" + topic,)],
            )
        links = graph.run(
            self.db,
            "find_path",
            node="java:a/Client.java.buy",
            end="java:b/src/main/java/Server.java.Server.buy",
            direction="forward",
        )
        self.assertEqual(links["evidence"][0]["line"], 3)
        self.assertEqual(
            self.db.execute("SELECT path FROM edges WHERE rel='feign_calls'").fetchall(), [("a/Client.java",)]
        )
        self.write("a/Client.java", client.replace("orders", "${host}"))
        engine.index(self.db, self.root, profile="qa")
        self.assertTrue(
            self.db.execute("SELECT dst FROM edges WHERE rel='feign_calls'")
            .fetchone()[0]
            .startswith("unresolved:")
        )
        self.assertFalse(
            self.db.execute("SELECT * FROM edges WHERE path='a/Client.java' AND rel='handles'").fetchall()
        )

    def test_view_publication_and_compatibility(self):
        schema = self.write("a/order.avsc", '{"type":"record","name":"Order","fields":[]}')
        self.git("init", "-q")
        first = self.commit()
        engine.index(self.db, self.root)
        self.assertTrue(graph.run(self.db, "references", node="avro:Order")["relationships"])
        with tempfile.TemporaryDirectory() as out:
            base = Path(out) / "base"
            head = Path(out) / "head"
            with engine.index_target(base) as db:
                engine.index(db, self.root, True, pins=[first], code=True)
                old = dict(db.execute("SELECT path,digest FROM files"))
            schema.write_text('{"type":"record","name":"Shipment","fields":[]}')
            second = self.commit()
            with self.assertRaises(ValueError), engine.index_target(head, base) as db:
                engine.index(db, self.root, True, pins=["bad"], code=True)
            self.assertFalse(head.exists())
            with engine.index_target(head, base) as db:
                self.assertEqual(engine.index(db, self.root, True, pins=[second], code=True)["reindexed"], 1)
                new = dict(db.execute("SELECT path,digest FROM files"))
            path = "a/order.avsc"
            check = {
                "tool": "schema_registry",
                "path": path,
                "base_digest": old[path],
                "head_digest": new[path],
                "compatible": False,
            }
            with closing(review.reader(base)) as before, closing(review.reader(head)) as after:
                report = review.compare(before, after, checks=[check])
                self.assertFalse(report["missing_compatibility_checks"])
                self.assertEqual(report["candidates"][0]["target"], "avro:Order")
                self.assertFalse(report["external_checks"][0]["compatible"])
                self.assertTrue(graph.run(after, "search_code", query="requests")["matches"])
            with closing(review.reader(base)) as before, closing(review.reader(head)) as after:
                self.assertRaises(
                    ValueError, review.compare, before, after, checks=[{**check, "base_digest": "wrong"}]
                )

    def test_exact_symbol_and_reference_filters(self):
        self.app.write_text('@app.get("/run")\ndef run():\n    requests.get("https://test.example/check")')
        engine.index(self.db, self.root)
        result = graph.run(self.db, "references", node="route:GET /run", kind="implementations")
        self.assertEqual(result["relationships"][0]["target"], "python:a/app.py.run")
        for kind in ("consumers", "callers"):
            refs = graph.run(self.db, "references", node="url:https://test.example/check", kind=kind)
            self.assertEqual(refs["relationships"][0]["citations"], [0])
            self.assertEqual(refs["evidence"][0]["line"], 3)

    def test_review_and_grading(self):
        self.write(
            "b/clients.py",
            'requests.get("https://shop.example/old")\nrequests.post("https://shop.example/old")',
        )
        self.app.write_text('@app.get("/old")\ndef run(): pass')
        engine.index(self.db, self.root)
        self.app.write_text("def run(): pass")
        with closing(sqlite3.connect(":memory:")) as new:
            engine.index(new, self.root)
            report = review.compare(self.db, new)
            links = report["head_context"][0]["locations"]
            self.assertEqual([(r["path"], r["line"]) for r in links], [("b/clients.py", 1)])
            row = report["candidates"][0]
        rule = {"minimum": 0.8}
        policy = {
            "rules": {"removed_route": rule},
            "grades": [{"candidate": row, "score": 0.9, "verdict": "verified"}],
        }
        self.assertEqual(review.grade([row], policy), [row])
        self.assertFalse(review.grade([dict(row, line=3)], policy))
        rule["suppress"] = True
        self.assertFalse(review.grade([row], policy))
        scores = evaluate(
            [
                {
                    "system": "native",
                    "task": "review",
                    "gold_files": ["a", "b"],
                    "ranked_files": ["a"],
                    "comments": [],
                }
            ]
        )
        self.assertEqual(scores[0]["files@5"]["hits"], 0)

    def test_observation_freshness(self):
        calls = []
        for name, env, second in [
            ("new", "qa", "59"),
            ("old", "qa", "01"),
            ("old", "prod", "59"),
            ("absent", "prod", "50"),
            ("clock", "qa", "59"),
            ("edge", "qa", "45"),
        ]:
            stamp = f"2025-01-01T00:00:{second}Z" if name != "clock" else "2025-01-01T00:02:00Z"
            calls.append(
                dict(
                    source="service:shop",
                    target="url:https://shop.example/" + name,
                    method="GET",
                    relation="observed_call",
                    environment=env,
                    observed_at=stamp,
                )
            )
        calls.append(
            dict(
                source="service:shop",
                target="url:https://shop.example/new",
                method="GET",
                relation="declared_call",
            )
        )
        self.write("a/trace.depvoyage.jsonl", "\n".join(map(json.dumps, calls)))
        engine.index(self.db, self.root)

        def run(**kw):
            return graph.run(self.db, "reconcile", node="service:shop", **kw)

        original = run()
        self.assertNotIn("window", original)
        result = run(environment="qa", max_age_seconds=15, as_of="2025-01-01T01:01:00+01:00")
        self.assertEqual(result["window"]["counts"], dict(current=2, stale=1, future=1, unseen=1))
        by_path = {p["target"].split("/")[-1]: p for p in result["pairs"]}
        self.assertFalse(by_path["new"]["observation"]["observed_only"])
        self.assertTrue(by_path["edge"]["observation"]["observed_only"])
        self.assertEqual(by_path["old"]["observation"]["age_seconds"], 59)
        self.assertEqual(by_path["old"]["observation"]["status"], "stale")
        self.assertIsNone(by_path["absent"]["observation"]["age_seconds"])
        self.assertEqual(result["evidence"], original["evidence"])
        for kw in [
            dict(environment="qa"),
            dict(max_age_seconds=60),
            dict(as_of="2025-01-01"),
            dict(environment="qa", max_age_seconds=15, as_of="2025-01-01"),
        ]:
            with self.assertRaises(ValueError):
                run(**kw)
        graph.restrict(self.db, ["other"])
        self.assertEqual(run(environment="qa", max_age_seconds=60)["pairs"], [])

    def test_http_reconciliation_separates_verbs(self):
        calls = [
            {
                "source": "service:orders",
                "relation": "observed_call",
                "target": "url:https://test.example/check",
                "method": method,
                "environment": "qa",
                "observed_at": "2025-01-01T00:00:00Z",
            }
            for method in ("GET", "POST")
        ]
        calls.append(
            {
                "source": "service:orders",
                "relation": "declared_call",
                "target": "url:https://test.example/check",
                "method": "GET",
            }
        )
        self.write("a/trace.depvoyage.jsonl", "\n".join(map(json.dumps, calls)))
        engine.index(self.db, self.root)
        pairs = graph.run(self.db, "reconcile", node="service:orders")["pairs"]
        self.assertEqual(
            {r["method"]: r["signals"] for r in pairs},
            {"GET": ["declared", "observed"], "POST": ["observed"]},
        )

    def test_reconciliation(self):
        self.write(
            "a/trace.depvoyage.jsonl",
            json.dumps(
                {
                    "source": "python:a/app.py.run",
                    "relation": "observed_call",
                    "method": "GET",
                    "target": "url:https://test.example/check",
                    "environment": "qa",
                    "observed_at": "2025-01-01T00:00:00Z",
                }
            ),
        )
        engine.index(self.db, self.root)
        pairs = graph.run(self.db, "reconcile", node="python:a/app.py.run")["pairs"]
        self.assertEqual(pairs[0]["signals"], ["observed", "static"])
        self.assertEqual(pairs[0]["missing"], ["declared"])

        self.write(
            "a/catalog.depvoyage.jsonl",
            json.dumps(
                {
                    "relation": "declared_call",
                    "method": "GET",
                    "source": "python:a/app.py.run",
                    "target": "url:https://test.example/check",
                }
            ),
        )
        engine.index(self.db, self.root)
        item = graph.run(self.db, "reconcile", node="python:a/app.py.run")["pairs"][0]
        self.assertFalse(item["missing"])
        self.assertEqual(item["last_seen"], {"qa": "2025-01-01T00:00:00Z"})
