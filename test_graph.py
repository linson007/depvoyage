"""End-to-end graph tests, including the optional grammar pack."""

import importlib.util
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import engine
import graph
from extractors import extract

LANGUAGES = all(
    importlib.util.find_spec(m)
    for m in ("tree_sitter", "tree_sitter_java", "tree_sitter_typescript", "tree_sitter_go")
)
DEMO = Path(__file__).with_name("demo")
WMS = "url:https://wms.example/release"
TOPIC = "topic:order.cancelled"
FIELD = "field:Order.quantity"


class GraphTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "demo"
        shutil.copytree(DEMO, self.root)
        self.path = self.root.parent / "example.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.result = engine.index(self.db, self.root)

    def run_tool(self, tool, **kwargs):
        return graph.run(self.db, tool, **kwargs)

    def test_change_and_slices(self):
        before = self.db.total_changes
        result = self.run_tool("simulate_change", node=FIELD, new_type="string")
        self.assertEqual([f["target"] for f in result["potential_conflicts"]], ["type:integer"])
        self.assertIn(WMS, result["node_types"])
        self.assertEqual(
            self.run_tool("simulate_change", node=FIELD, new_type="integer")["potential_conflicts"], []
        )
        self.assertFalse(
            self.run_tool("simulate_change", node="field:unknown", new_type="string")[
                "type_requirements_found"
            ]
        )
        self.assertEqual(before, self.db.total_changes)
        path = self.run_tool("find_path", node=WMS, end=FIELD, direction="backward")
        self.assertTrue(path["path_found"])
        self.assertFalse(self.run_tool("find_path", node=WMS, end=FIELD, direction="forward")["path_found"])
        self.assertIn(
            "controls",
            {
                e["relation"]
                for e in self.run_tool("expand_node", node=WMS, direction="backward", depth=3)["evidence"]
            },
        )

    def test_folder_limit_and_stale_evidence(self):
        result = self.run_tool("expand_node", node=WMS)
        doc = next(e for e in result["evidence"] if e["relation"] == "mentions")
        args = {"path": "partners/guide.md", "line": 3, "digest": doc["digest"]}
        self.assertIn("whole", self.run_tool("get_evidence", **args)["untrusted_excerpt"])
        limited = sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)
        self.addCleanup(limited.close)
        graph.restrict(limited, ["warehouse"])
        with self.assertRaises(ValueError):
            graph.run(limited, "get_evidence", **args)
        self.assertFalse(engine.query(limited, "purchase")["matches"])
        scoped = graph.run(limited, "expand_node", node=TOPIC, depth=10)
        self.assertTrue(scoped["evidence"])
        self.assertTrue(all(f["evidence"].startswith("warehouse/") for f in scoped["evidence"]))
        (self.root / args["path"]).write_text("updated\n\nhttps://wms.example/release NEW")
        engine.index(self.db, self.root)
        with self.assertRaises(ValueError):
            self.run_tool("get_evidence", **args)

    def test_manifest_and_python(self):
        self.assertEqual(engine.query(self.db, "void purchase")["matches"][0], "alias:void purchase")
        malformed = self.root / "broken.depvoyage.jsonl"
        malformed.write_text('{"source":"a:b","relation":"observed_call","target":"x:y"}')
        self.assertIn(("broken.depvoyage.jsonl", "ValueError"), engine.index(self.db, self.root)["errors"])
        source = "def refund(order):\n    amount = order.total\n    return amount\n"
        self.assertIn(
            ("value:python:r.py.refund:amount", "flows_to", "python:r.py.refund", 3), extract("r.py", source)
        )
        self.assertEqual(extract("r.py", 'log.post("hello")'), [])
        self.assertIn("unresolved:", extract("r.py", "requests.post(dynamic)")[0][2])
        self.assertEqual(extract("r.py", 'requests.post(os.getenv("WMS_URL"))')[0][2], "config:./WMS_URL")

    def test_mcp(self):
        def call(name, **arguments):
            return {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": name, "arguments": arguments},
            }

        requests = [
            call("expand_node", node=WMS),
            call("find_path", node=TOPIC, end=WMS),
            call("simulate_change", node=FIELD, new_type="string"),
            call("expand_node", node=WMS, direction="bad"),
            call("get_evidence", path="foo", line=True, digest="x"),
            call("expand_node", node=WMS, depth=0),
            call("simulate_change", node=FIELD, new_type="int", write=True),
        ]
        output = subprocess.check_output(
            [sys.executable, engine.__file__, "--db", str(self.path), "serve"],
            input="".join(json.dumps(m) + "\n" for m in requests),
            text=True,
            timeout=5,
        )
        responses = [json.loads(line)["result"] for line in output.splitlines()]
        self.assertEqual(len(responses), len(requests))
        self.assertIn("whole", str(responses[0]))
        self.assertTrue(json.loads(responses[1]["content"][0]["text"])["path_found"])
        self.assertTrue(json.loads(responses[2]["content"][0]["text"])["potential_conflicts"])
        self.assertTrue(all(x["isError"] for x in responses[3:]))

    @unittest.skipUnless(LANGUAGES, "Install requirements-languages.txt")
    def test_languages_and_git_snapshot(self):
        self.assertEqual(self.result["errors"], [])
        for suffix, text in [
            ("java", 'class A {void f(){ logger.send("x"); }}'),
            ("ts", 'const a = "fetch(url)"; // consumer.subscribe({topic:"abc"})'),
            ("go", 'package app\nfunc run(){ unrelated.Get("https://example.org") }\n'),
        ]:
            self.assertEqual(extract("test." + suffix, text), [])
        self.assertIn("unresolved:", extract("a.ts", "fetch(target)")[0][2])
        self.assertIn(
            ("java:a.java.A.handle", "consumes", TOPIC, 1),
            extract("a.java", 'class A { @KafkaListener(topics="order.cancelled") void handle(){} }'),
        )

        def git(*args):
            subprocess.check_call(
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
                ]
            )

        git("init", "-q")
        git("add", ".")
        git("commit", "-qm", "snapshot")
        for git_mode in (False, True):
            self.assertFalse(engine.index(self.db, self.root, git_mode)["errors"])
            for end in (WMS, "url:https://carrier.example/status"):
                result = self.run_tool(
                    "find_path", node="alias:void purchase", end=end, depth=12, direction="forward"
                )
                self.assertTrue(result["path_found"])
                self.assertIn("orders/OrderController.java:5", {e["evidence"] for e in result["evidence"]})
                if git_mode:
                    self.assertTrue(all("commit" in e for e in result["evidence"]))
                if end != WMS:
                    observed = next(e for e in result["evidence"] if e["provenance"] == "observed")
                    self.assertEqual(observed["environment"], "staging")
        (self.root / "orders/application.properties").write_text("orders.topic=other")
        git("commit", "-qam", "reroute")
        self.assertEqual(engine.index(self.db, self.root, True)["reindexed"], 1)
        self.assertFalse(self.run_tool("find_path", node="alias:void purchase", end=WMS)["path_found"])
        self.assertTrue(
            self.run_tool("find_path", node="alias:void purchase", end="topic:other")["path_found"]
        )
