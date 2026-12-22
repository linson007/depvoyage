"""Mixed compiler, Git delta and access-boundary regression."""

import importlib.util
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import go_analysis
import graph
import java_analysis
from test_compiler import INSTALLED

MIXED = (
    INSTALLED
    and shutil.which("go")
    and shutil.which("javac")
    and all(importlib.util.find_spec(name) for name in ("tree_sitter_go", "tree_sitter_java"))
)


def commit(repo):
    for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "snapshot"]):
        subprocess.run(
            [
                "git",
                "-C",
                str(repo),
                "-c",
                "user.name=Fixture",
                "-c",
                "user.email=fixture@example.org",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            check=True,
        )


@unittest.skipUnless(MIXED, "Install all optional compilers and language dependencies")
class MixedIndex(unittest.TestCase):
    def test_index_and_restrict(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve() / "checkouts"
            orders = root / "orders"
            hidden = root / "internal"
            orders.mkdir(parents=True)
            hidden.mkdir()
            (orders / "Publish.java").write_text("""class Publish {
 void emit() { kafkaTemplate.send("order.cancelled", event); }
 void process() { emit(); }
}""")
            (orders / "charge.py").write_text("""from .money import format_amount
def charge(amount):
    return format_amount(amount)
""")
            (orders / "money.py").write_text("""def format_amount(value):
    return value * 100
""")
            (orders / "client.ts").write_text("""import { validate } from "./validation";
async function handle() {
  await consumer.subscribe({topic:"order.cancelled"});
  await validate();
}""")
            validation = orders / "validation.ts"
            validation.write_text('export function validate() {fetch("https://carrier.example/check")}')
            (orders / "tracking.go").write_text("""package orders
func refresh(){track()}
func track(){http.Get("https://carrier.example/check")}
""")
            (hidden / "sink.py").write_text("""@broker.subscriber("order.cancelled")
def log(event):
    requests.post("https://sensitive.example/audit", json=event)
""")
            commit(orders)
            commit(hidden)
            opts = {"git_mode": True, "typescript": True, "java": True, "go": True}
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertFalse(engine.index(db, root, **opts)["errors"])

            def query(endpoint):
                return graph.run(
                    db,
                    "find_path",
                    node="java:orders/Publish.java.Publish.process",
                    end=endpoint,
                    depth=10,
                    direction="forward",
                )["path_found"]

            self.assertTrue(query("url:https://sensitive.example/audit"))
            self.assertTrue(query("url:https://carrier.example/check"))
            validation.write_text('export function validate() {fetch("https://carrier.example/v2")}')
            (orders / "money.py").rename(orders / "pricing.py")
            commit(orders)
            with (
                patch.object(java_analysis, "compile_files", side_effect=AssertionError),
                patch.object(go_analysis, "compile_files", side_effect=AssertionError),
            ):
                delta = engine.index(db, root, **opts)
            self.assertEqual(delta, {"reindexed": 3, "removed": 1, "errors": []})
            self.assertTrue(query("url:https://carrier.example/v2"))
            self.assertFalse(query("url:https://carrier.example/check"))
            other = sqlite3.connect(":memory:")
            self.addCleanup(other.close)
            engine.index(other, root, **opts)
            for table in (
                "files",
                "words",
                "bindings",
                "regions",
                "edges",
                "excerpts",
                "revisions",
                "concepts",
            ):
                sql = "SELECT * FROM " + table
                self.assertCountEqual(db.execute(sql).fetchall(), other.execute(sql).fetchall(), table)
            graph.restrict(db, ["orders"])
            self.assertFalse(query("url:https://sensitive.example/audit"))
            self.assertTrue(query("url:https://carrier.example/v2"))
            self.assertNotIn("sensitive", str(engine.query(db, "cancel", 8)))
            status = graph.run(db, "index_status")
            self.assertEqual(list(status["revisions"]), ["orders/"])
            self.assertEqual(status["files"], 6)
            self.assertEqual(status["enabled_compilers"], [".go", ".java", ".ts"])
            self.assertEqual(status["mode"], "git")


class StatusTest(unittest.TestCase):
    def test_visibility_and_optional_arguments(self):
        import json

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("orders", "hidden"):
                (root / folder).mkdir()
                (root / folder / "bad.py").write_text("def (")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            engine.index(db, root)
            self.assertEqual(graph.run(db, "index_status")["parse_errors"], 2)
            graph.restrict(db, ["orders"])
            params = {"name": "index_status"}
            req = {"id": 1, "method": "tools/call", "params": params, "jsonrpc": "2.0"}
            status = json.loads(engine.dispatch(db, req)["result"]["content"][0]["text"])
            self.assertEqual(status["files"], 1)
            self.assertEqual(status["parse_errors"], 1)
            self.assertEqual(status["error_samples"][0]["path"], "orders/bad.py")
            self.assertEqual(status["mode"], "filesystem")
            self.assertTrue(status["last_completed_refresh"])
            self.assertFalse(status["truncated"])
            params["arguments"] = {"allow": ["hidden"]}
            self.assertTrue(engine.dispatch(db, req)["result"]["isError"])
