"""Regression cases for the December review of the public query and index contracts."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, gateway, graph, json_util, semantic


class ReviewTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.path = self.root / "test.sqlite"
        self.path.touch(mode=0o600)
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)

    def write(self, path, text):
        file = self.root / path
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_text(text)
        return file

    def index(self, **options):
        return engine.index(self.db, self.root, **options)

    def test_sibling_and_ambiguous_packages(self):
        self.write("a/pkg/m.py", "def f(): pass")
        self.write("b/main.py", "from pkg.m import f\ndef run(): f()")
        self.index()

        def callers():
            return graph.python_impact(self.db, "a/pkg/m.py", "f")["files"]

        self.assertEqual(callers(), ["b/main.py"])
        duplicate = self.write("c/pkg/m.py", "def f(): pass")
        self.index()
        self.assertEqual(callers(), [])
        duplicate.unlink()
        self.index()
        self.assertEqual(callers(), ["b/main.py"])
        graph.restrict(self.db, ["a"])
        self.assertEqual(callers(), [])

    def test_constructor_fields(self):
        self.write("a/lib.py", "class Client:\n def send(self): pass")
        self.write(
            "a/use.py",
            "from lib import Client\nclass Service:\n def __init__(self, client: Client): self.client=client\n def run(self): self.client.send()",
        )
        self.index()
        self.assertTrue(
            list(
                self.db.execute(
                    "SELECT * FROM bindings WHERE role='py_receiver' AND symbol='a/@instance:lib.Client.send'"
                )
            )
        )

    def test_avro_lines(self):
        self.write(
            "a.avsc",
            """{"type":"record","name":"X","fields":[
        {"name":"nested","type":{"type":"record","name":"Inner","fields":[{"name":"X","type":"int"}]}},
        {"name":"X","type":"string"}]}""",
        )
        self.index()
        self.assertEqual(self.db.execute("SELECT line FROM edges WHERE dst='type:string'").fetchone(), (3,))

    def test_cache_exclusion_and_unreadable(self):
        source = self.write("build/job.py", "def once(): pass")
        self.write("other/new.py", "bad :=")
        options = dict(include=["build"], exclude=["other"], fast=True)
        self.assertEqual(self.index(**options)["errors"], [])
        with patch.object(Path, "read_bytes", side_effect=AssertionError):
            self.assertEqual(self.index(**options)["reindexed"], 0)
        source.write_text("def twice(): pass")
        with patch.object(Path, "read_bytes", side_effect=PermissionError):
            self.assertIn("PermissionError", self.index(**options)["errors"][0][1])
        self.assertFalse(list(self.db.execute("SELECT * FROM bindings")))
        self.assertEqual(self.index(**options)["reindexed"], 1)
        self.assertIn("line 1", self.index()["errors"][0][1])
        with self.assertRaises(ValueError):
            self.index(include=[".git"])

    def test_manifests(self):
        self.write("package.json", '{"name":"app","dependencies":{"@team/lib":"secret"}}')
        self.write("requirements.txt", "Example_Project>=2\nhttps://secret/path")
        self.write("build.gradle.kts", 'implementation("org.example:lib:1")')
        self.write("go.mod", "module example\nrequire (\n example.org/mod v1.0.0\n)")
        if sys.version_info >= (3, 11):
            self.write(
                "pyproject.toml", '[project]\nname="Example-Project"\ndependencies=["Example_Project"]'
            )
        self.assertEqual(self.index(code=True)["errors"], [])
        self.assertEqual(
            {r[0] for r in self.db.execute("SELECT dst FROM edges WHERE rel='depends_on'")},
            {"npm:@team/lib", "pypi:example-project", "maven:org.example:lib", "gomod:example.org/mod"},
        )
        self.assertNotIn("secret", str(list(self.db.execute("SELECT * FROM excerpts"))))

    def test_limits_and_search(self):
        self.write("app/package.json", '{"name":"app","dependencies":{"lib":"*"}}')
        self.index()
        result = graph.find_path(self.db, "unseen", "unseen")
        self.assertEqual(result["status"], "unknown_node")
        self.assertEqual(result["matches"], [])
        result = graph.find_path(self.db, "npm:app", "npm:lib", depth=1)
        self.assertIn("depth_limit", result["search_incomplete"])
        self.assertEqual(result["status"], "incomplete")
        self.assertIn("missing", graph.run(self.db, "analyze_impact", intent="missing")["searched_terms"])

    def test_grant_and_audit(self):
        self.index()
        policy = self.write(
            "policy",
            json.dumps({"users": {str(os.getuid()): {"folders": ["app"], "tools": ["index_status"]}}}),
        )
        log = self.root / "audit"

        def ask(method, **params):
            return gateway.authorized(
                self.path,
                policy,
                log,
                os.getuid(),
                {"jsonrpc": "2.0", "method": method, "params": params, "id": 1},
            )

        self.assertEqual([t["name"] for t in ask("tools/list")["result"]["tools"]], ["index_status"])
        self.assertIn("result", ask("tools/call", name="index_status"))
        with patch.object(gateway, "AUDIT_BYTES", 1):
            self.assertIn("error", ask("tools/call", name="search_code"))
        self.assertEqual(len(list(self.root.glob("audit.*"))), 1)
        self.assertEqual(json.loads(log.read_text())["outcome"], "denied")

    def test_failure_isolation(self):
        self.index()
        stream = "".join(json.dumps(dict(jsonrpc="2.0", id=i, method="ping")) + "\n" for i in (1, 2))
        output = io.StringIO()
        with (
            patch.object(sys, "argv", ["depvoyage", "--db", str(self.path), "serve"]),
            patch.object(sys, "stdin", io.StringIO(stream)),
            patch.object(sys, "stdout", output),
            patch.object(engine, "dispatch", side_effect=[RuntimeError(), {"id": 2, "result": {}}]),
        ):
            engine.main()
        replies = list(map(json.loads, output.getvalue().splitlines()))
        self.assertEqual([r["id"] for r in replies], [1, 2])
        self.assertIn("error", replies[0])

    def test_artifact_limit(self):
        with patch.object(json_util, "MAX_ARTIFACT", 3):
            with self.assertRaises(ValueError):
                json_util.read_artifact(self.write("batch", "1234"))

    def test_semantic_best(self):
        try:
            import numpy as np
        except ImportError:
            self.skipTest("Requires numpy")
        self.write("x.py", "pass")
        self.index()
        for label, score in (("a", 0.3), ("best", 0.9)):
            self.db.execute("INSERT INTO files VALUES(?,?,NULL)", (label, label))
            self.db.execute(
                "INSERT INTO concepts VALUES(?,'node',?,1,?)",
                (label, label, np.array([score], dtype="<f4").tobytes()),
            )
        with (
            patch.object(semantic, "model", return_value=(np, None, None)),
            patch.object(semantic, "encode", return_value=[[1.0]]),
        ):
            self.assertEqual(semantic.discover(self.db, "query")["matches"][0]["label"], "best")

    def test_retention_toggle_preserves_facts(self):
        self.write("app.py", "def lookup(): return 42")
        self.index()
        before = list(self.db.execute("SELECT * FROM bindings"))
        self.assertEqual(self.index(code=True)["reindexed"], 0)
        self.assertTrue(list(self.db.execute("SELECT * FROM chunks")))
        self.assertEqual(self.index()["reindexed"], 0)
        self.assertFalse(list(self.db.execute("SELECT * FROM chunks")))
        self.assertEqual(before, list(self.db.execute("SELECT * FROM bindings")))

    def test_malformed_shapes(self):
        from depvoyage import scip, extractors
        import random

        rng = random.Random(42)
        for _ in range(200):
            value = rng.choice([None, True, -1, {}, [], "abc", [rng.randint(-20, 20)]])
            key = rng.choice(["range", "singleLineRange", "multiLineRange"])
            with self.assertRaises(ValueError):
                scip.location({key: value})
            row = {"source": "file:a", "target": "file:b", "relation": "alias"}
            row[rng.choice(tuple(row))] = value
            with self.assertRaises(ValueError):
                list(extractors.manifest("test", json.dumps(row)))
        with self.assertRaises(ValueError):
            list(
                extractors.manifest(
                    "test", '{"source":"file:a","source":"file:b","relation":"alias","target":"file:c"}'
                )
            )

    def test_review_recovered_file(self):
        from depvoyage import review

        file = self.write("package.json", "{")
        self.index()
        file.write_text('{"dependencies":{"lib":"*"}}')
        with sqlite3.connect(":memory:") as head:
            engine.index(head, self.root)
            result = review.compare(self.db, head)
            self.assertEqual(result["resolved_parse_errors"], ["package.json"])
            self.assertEqual(result["candidates"][0]["category"], "added_dependency")
        head.close()
