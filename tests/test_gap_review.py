"""Regressions from the December gap review."""

import importlib.util
import json
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from depvoyage import compatibility, engine, graph, java_context, review, web
from depvoyage.extractors import extract
from tests.test_service_links import GENERATED, GO, METHOD, installed


class GapReview(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.root = self.home / "src"
        self.root.mkdir()
        self.db = self.index()

    def write(self, path, body):
        target = self.root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(body)
        return target

    def index(self, name=":memory:"):
        db = sqlite3.connect(name)
        self.addCleanup(db.close)
        engine.index(db, self.root)
        return db

    def test_graph_bounds(self):
        self.write(
            "svc/app.py",
            "".join(f'def send{i}(): broker.publish("orders", i)\n' for i in range(70))
            + '@broker.subscriber("orders")\ndef listen(): pass',
        )
        self.write("svc/isolated.py", 'requests.get("https://only.example")')
        engine.index(self.db, self.root)
        for direction in ("forward", "both"):
            result = graph.find_path(
                self.db, "python:svc/app.py.send0", "python:svc/app.py.listen", direction=direction
            )
            self.assertTrue(result["path_found"])
            self.assertFalse(result["truncated"])
        self.assertFalse(graph.expand_node(self.db, "python:svc/isolated.py")["truncated"])
        for n in range(70):
            engine.store_edge(self.db, "svc/app.py", "field:x", "maps_to", f"field:{n}", n + 1)
        engine.store_edge(self.db, "svc/app.py", "field:69", "requires", "type:int", 71)
        result = graph.simulate_change(self.db, "field:x", "string")
        self.assertEqual(result["potential_conflicts"][0]["target"], "type:int")
        self.assertEqual(len(result["evidence"]), 50)
        graph.restrict(self.db, ["svc"])
        self.assertTrue(graph.code_slice(self.db, "python:svc/app.py.send0", "forward")["regions"])

    def test_python_coverage(self):
        path = "shop/src/pkg/core.py"
        self.write(path, "def buy(): pass")
        self.write("shop/src/pkg/__init__.py", "from .core import buy")
        self.write("shop/src/app.py", "from pkg import buy\ndef run(): buy()")
        self.write("other/api.py", "from shop.pkg.core import buy\ndef run(): buy()")
        self.write("other/bad.py", "def (")
        self.write("other/build/skip.py", "pass")
        self.write("other/input.rs", "")
        engine.index(self.db, self.root)
        result = graph.python_impact(self.db, path, "buy")
        self.assertEqual(result["referencing_files"], ["other/api.py", "shop/src/app.py"])
        self.assertEqual(result["parse_errors"], 1)
        self.assertEqual(graph.python_impact(self.db, path, "bye")["status"], "unknown_symbol")
        self.assertEqual(graph.python_impact(self.db, "wrong.py", "buy")["status"], "unknown_path")
        self.assertEqual(
            graph.run(self.db, "analyze_impact", intent="missing")["skipped"],
            {"folders": {"build": 1}, "unsupported_files": 1, "unsupported_files_by_extension": {".rs": 1}},
        )
        graph.restrict(self.db, ["shop"])
        self.assertEqual(graph.python_impact(self.db, path, "buy")["parse_errors"], 0)
        self.assertIsNone(graph.index_status(self.db)["skipped"])

    def test_service_routes_and_refresh(self):
        self.write("caller/client.py", 's=requests.Session()\ndef send(): s.post("https://shop/orders")')
        handler = 'r=APIRouter(prefix="/orders")\n@r.post("/")\ndef create(): pass'
        self.write(
            "shop/api.py",
            handler.replace('prefix="/orders"', 'prefix=""').replace('post("/")', 'post("/orders")'),
        )
        peer = self.write(
            "other/api.py",
            'bp=Blueprint("api",__name__)\n@bp.route("/orders",methods=["POST"])\ndef create(): pass',
        )
        engine.index(self.db, self.root)

        def linked(folder):
            return graph.find_path(self.db, "python:caller/client.py.send", f"python:{folder}/api.py.create")[
                "path_found"
            ]

        self.assertTrue(linked("shop"))
        self.assertFalse(linked("other"))
        for suffix in (":", "!", '"', "/", "'"):
            self.assertEqual(len(graph.locate_code(self.db, "POST /orders" + suffix)["matches"]), 3)
        peer.unlink()
        engine.index(self.db, self.root)
        self.assertTrue(linked("shop"))
        self.assertIn("route:POST /orders", str(graph.expand_node(self.db, "python:shop/api.py.create")))
        self.write("caller/client.py", "def send(): other.post('https://shop/orders')")
        engine.index(self.db, self.root)
        self.assertFalse(linked("shop"))
        self.assertIn("route:POST /orders/", str(extract("x.py", handler)))
        self.assertIn("unresolved:", str(extract("x.py", "requests.request('POST',dynamic)")))
        output = extract(
            "x.py",
            'p=KafkaProducer()\np.send("paid",x)\nc=AIOKafkaConsumer("paid")\nself.client.get("https://shop/items")',
        )
        self.assertEqual([r[1] for r in output], ["publishes", "consumes", "calls_get"])

    @unittest.skipUnless(
        installed("tree_sitter", "tree_sitter_go", "tree_sitter_java", "tree_sitter_typescript"),
        "language pack",
    )
    def test_language_forms(self):
        self.write("go.mod", "module shop")
        self.write("api.go", GO)
        self.write("gen/test_grpc.pb.go", GENERATED)
        self.write("service.go", METHOD)
        self.write("src/main/resources/application.properties", "server.servlet.context-path=/v1")
        self.write(
            "src/main/java/C.java",
            """class C { KafkaTemplate<String,String> events;
            @RabbitListener(queues="paid") @GetMapping("/orders") void buy(){
            events.send("ok",x); streamBridge.send("next",x);
            restTemplate.exchange("https://shop",HttpMethod.POST,x); }}""",
        )
        self.write(
            "calls.go",
            """package shop
import "github.com/segmentio/kafka-go"
func f(){ c:=kafka.ReaderConfig{Topic:"paid"}; http.HandleFunc("GET /go",handler); http.NewRequest("PUT","https://shop",nil) }
""",
        )
        for ext in ("mjs", "js", "tsx"):
            self.write("test." + ext, 'axios({url:"https://shop/api"})')
        self.assertFalse(engine.index(self.db, self.root)["errors"])
        self.assertTrue(
            graph.find_path(self.db, "go:api.go.Buy", "go:service.go.Server.Charge", direction="forward")[
                "path_found"
            ]
        )
        rows = list(self.db.execute("SELECT rel,dst FROM edges"))
        for item in (
            ("handles", "route:GET /v1/orders"),
            ("handles", "route:GET /go"),
            ("publishes", "topic:ok"),
            ("publishes", "topic:next"),
            ("calls_put", "url:https://shop"),
            ("calls_post", "url:https://shop"),
        ):
            self.assertIn(item, rows)
        self.assertEqual(rows.count(("consumes", "topic:paid")), 2)
        self.assertEqual(rows.count(("calls_get", "url:https://shop/api")), 3)

    def test_schema_changes(self):
        def schema(typ, service):
            self.write("api.proto", "message A { " + typ + " id = 1; }" + service)
            self.write(
                "api.avsc",
                json.dumps({"type": "record", "name": "B", "fields": [{"name": "id", "type": typ}]}),
            )

        schema("string", "service Shop { rpc Send(A) returns (A); }")
        before = self.index()
        schema("bytes", "")
        after = self.index()
        with (
            patch.object(compatibility, "blob", return_value=b""),
            patch.object(compatibility, "registry_check", side_effect=[ValueError(), {"compatible": False}]),
        ):
            result = review.compare(
                before,
                after,
                live=dict(
                    root=self.root, registry="https://test", subjects={"api.proto": "a", "api.avsc": "b"}
                ),
            )
        self.assertCountEqual(
            [c["category"] for c in result["candidates"]], ["changed_type", "changed_type", "removed_rpc"]
        )
        self.assertEqual(result["missing_compatibility_checks"], ["api.avsc"])
        self.assertEqual(result["incompatible"], ["api.proto"])

    @unittest.skipUnless(importlib.util.find_spec("yaml"), "PyYAML")
    def test_relative_operations(self):
        for servers in ("", "servers: [{url: /v1}]\n"):
            self.write("openapi.yaml", "openapi: 3.0.0\n" + servers + "paths: {/orders: {post: {}}}")
            before = self.index()
            self.write("openapi.yaml", "openapi: 3.0.0\npaths: {}")
            self.assertEqual(
                review.compare(before, self.index())["candidates"][0]["category"], "removed_operation"
            )

    def test_gate(self):
        self.write("broken.py", "def (")
        base, head = self.home / "old", self.home / "new"
        self.index(base)
        self.write("ok.py", "pass")
        self.index(head)

        def gate(*args):
            return subprocess.run(
                [sys.executable, "-m", "depvoyage.review", base, head, "--gate", *args],
                capture_output=True,
                check=False,
            )

        self.assertEqual(gate().returncode, 0)
        self.write("broken.py", "def [")
        self.index(head)
        self.assertEqual(gate().returncode, 2)
        self.write("a.proto", "message A {}")
        db = self.index(head)
        digest = db.execute("SELECT digest FROM files WHERE path='a.proto'").fetchone()[0]
        checks = self.home / "checks"
        checks.write_text(
            json.dumps([dict(tool="schema_registry", compatible=False, path="a.proto", head_digest=digest)])
        )
        self.assertEqual(gate("--checks", checks).returncode, 1)

    def test_scip_merge(self):
        for p in ("a.py", "b.py"):
            self.write(p, "pass")
        engine.index(self.db, self.root)
        self.db.execute("INSERT INTO revisions VALUES('','head')")
        self.db.commit()

        def ingest(path):
            doc = {"relativePath": path, "occurrences": [{"symbol": "a", "range": [0, 0, 1]}]}
            java_context.ingest(self.db, {"documents": [doc]}, "", "head")

        ingest("a.py")
        ingest("b.py")
        ingest("b.py")
        extra = {"relativePath": "a.py", "occurrences": [{"symbol": "b", "range": [0, 0, 1]}]}
        self.assertEqual(java_context.ingest(self.db, {"documents": [extra]}, "", "head"), 1)
        with self.assertRaises(ValueError):
            java_context.ingest(self.db, {"documents": [{"relativePath": "a.py"}]}, "", "head")
        self.assertEqual(self.db.execute("SELECT count(*) FROM occurrences").fetchone()[0], 3)
        java_context.ingest(self.db, {"documents": [extra]}, "", "head", replace=True)
        with self.assertRaises(ValueError):
            ingest("missing.py")
        self.assertEqual(self.db.execute("SELECT count(*) FROM occurrences").fetchone()[0], 2)

    def test_rank_before_limit(self):
        for i in range(501):
            self.write(f"shop/a{i}.py", "common=1")
        self.write("shop/z.py", "common=rare")
        engine.index(self.db, self.root, code=True)
        graph.restrict(self.db, ["shop"])
        self.assertEqual(graph.search_code(self.db, "common rare")["matches"][0]["path"], "shop/z.py")

    def test_dashboard(self):
        w = web.Workspace(self.home / "web")
        self.assertTrue(w.run("summary")["traces"])
        edge = next(e for e in w.run("links") if e["relation"] == "handles")
        (route,) = w.run("api", args={"method": "POST"})["items"]
        self.assertEqual(route["name"], "/v1/orders/cancel")
        (citation,) = route["evidence"]
        for location in (edge, citation):
            review = w.run("file_review", args={k: location[k] for k in ("path", "line", "digest")})
            self.assertIn("/v1/orders/cancel", review["source"]["untrusted_lines"][0])
        self.assertTrue(
            w.run(
                "plan_business_change",
                args={"requirement": "partial order cancellation", "conditions": ["paid", "before_dispatch"]},
            )["blockers"]
        )
        path = self.write("x.py", "def start(): pass")
        key = w.run("add", value=str(self.root))["key"]
        self.assertTrue(w.run("search_code", key, args={"query": "start"})["matches"])
        path.write_text("pass")
        w.run("refresh", key)
        self.assertFalse(w.run("search_code", key, args={"query": "start"})["matches"])
        w.run("remove", key)
        self.assertTrue(path.exists())
        with self.assertRaises(ValueError):
            w.run("summary", key)

    def test_dashboard_search_context(self):
        w = web.Workspace(self.home / "web")
        self.write("notes.py", "\n".join(f"value_{i} = {i}" for i in range(1, 15)))
        key = w.run("add", value=str(self.root))["key"]
        hit = w.run("search_code", key, args={"query": "value_9", "strategy": "literal"})["matches"][0]
        self.assertEqual((hit["start"], hit["line"]), (7, 9))
        self.assertEqual(hit["body"].splitlines()[2], "value_9 = 9")

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_kotlin"), "Kotlin grammar")
    def test_kotlin(self):
        source = """@RequestMapping("/shop")
class Orders {
@GetMapping("/orders")
fun orders() {
    kafkaTemplate.send("paid", data)
    other.get("https://unrelated")
    client.get("https://shop/$id")
}
}
"""
        rows = extract("Orders.kt", source)
        self.assertEqual(rows[0][2], "route:GET /shop/orders")
        self.assertEqual(rows[1][2:], ("topic:paid", 5))
        self.assertTrue(rows[2][2].startswith("unresolved:"))
        self.assertEqual(len(rows), 3)

    def test_incremental_matches_clean_index(self):
        source = '@app.get("/items")\ndef items(): pass'
        caller = self.write("client/http.py", 'requests.get("https://shop/items")')
        other = self.write("shop/api.py", source)
        duplicate = self.root / "backup/api.py"

        def compare(changed, removed):
            reads = []
            original = Path.read_bytes

            def read(file):
                reads.append(file)
                return original(file)

            with patch.object(Path, "read_bytes", read):
                stats = engine.index(self.db, self.root)
            self.assertEqual((stats["reindexed"], stats["removed"]), (changed, removed))
            clean = self.index()
            self.assertEqual(len(reads), graph.index_status(clean)["files"])
            for table in ("edges", "bindings", "words", "concepts", "files", "excerpts"):
                self.assertCountEqual(
                    self.db.execute("SELECT * FROM " + table), clean.execute("SELECT * FROM " + table)
                )

        compare(2, 0)
        self.write("backup/api.py", source)
        compare(1, 0)
        caller.write_text('requests.get("https://backup/items")')
        compare(1, 0)
        other.rename(other.with_name("routes.py"))
        compare(1, 1)
        duplicate.unlink()
        compare(0, 1)

    def test_added_extensions_in_git_and_filesystem(self):
        import shutil

        if not shutil.which("git"):
            self.skipTest("Git required")
        for ext in ("kt", "tsx", "mjs"):
            self.write("shop/code." + ext, "// sample")
        for command in (
            ["init", "-q"],
            ["add", "."],
            [
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                "commit",
                "-qm",
                "fixture",
            ],
        ):
            subprocess.run(["git", "-C", self.root, *command], check=True)
        engine.index(self.db, self.root)
        before = list(self.db.execute("SELECT path FROM files ORDER BY path"))
        self.assertEqual(len(before), 3)
        engine.index(self.db, self.root, git_mode=True)
        self.assertEqual(before, list(self.db.execute("SELECT path FROM files ORDER BY path")))

    def test_dashboard_imports_and_mcp(self):
        from tests.test_providers import graphify, repowise

        self.write("orders/app.py", 'def submit():\n    requests.post("https://queue.example/orders")\n')
        self.write("warehouse/app.py", 'def release():\n    requests.post("https://wms.example/release")\n')
        workspace = web.Workspace(self.home / "web")
        key = workspace.run("add", value=str(self.root))["key"]
        for name, export in (("graphify", graphify()), ("repowise", repowise())):
            artifact = self.home / (name + ".json")
            artifact.write_text(json.dumps(export))
            with self.assertRaises(ValueError):
                workspace.run("import", key, str(artifact), {"provider": name})
            workspace.run("import", key, str(artifact), {"provider": name, "attest": True})
            self.assertGreater(workspace.run("summary", key)["status"]["exports"][name]["active"], 0)
        config = workspace.run("summary", key)["mcp"]
        output = subprocess.check_output(
            [config["command"], *config["args"]],
            input='{"jsonrpc":"2.0","method":"tools/list","id":1}\n',
            cwd=self.home,
            text=True,
        )
        self.assertEqual(len(json.loads(output)["result"]["tools"]), len(graph.TOOLS))
