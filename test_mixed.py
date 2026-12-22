"""Mixed compiler, Git delta and access-boundary regression."""

import importlib.util
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import engine
import go_analysis
import graph
import java_analysis
from test_compiler import INSTALLED

JAVA_GO = (
    shutil.which("go")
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


@unittest.skipUnless(JAVA_GO, "Requires Java and Go compilers and grammars")
class MixedIndex(unittest.TestCase):
    def test_visible_callers_cannot_probe_hidden_declarations(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            orders = root / "orders"
            hidden = root / "internal"
            orders.mkdir()
            hidden.mkdir()
            (orders / "Client.java").write_text("class Client { void run() { Pricing.quote(); } }")
            (orders / "client.go").write_text(
                'package orders\nimport "example.local/pricing"\nfunc Run() { pricing.Quote() }\n'
            )
            (hidden / "go.mod").write_text("module example.local/pricing\n")

            def reports():
                # Force resolution from scratch even when only hidden files change.
                db = sqlite3.connect(":memory:")
                self.addCleanup(db.close)
                self.assertFalse(engine.index(db, root, java=True, go=True)["errors"])
                graph.restrict(db, ["orders"])
                status = graph.run(db, "index_status")
                self.assertFalse(status["truncated"])
                return [status[key] for key in ("java_unresolved_calls", "go_unresolved_calls")]

            missing = reports()
            for report in missing:
                self.assertEqual(report["count"], 1)
                self.assertEqual(report["samples"][0]["reason"], "no_declaration")
            java = hidden / "Pricing.java"
            go = hidden / "pricing.go"
            java.write_text("class Pricing { static native void quote(); }")
            go.write_text("package pricing\nfunc Quote()\n")
            self.assertEqual(reports(), missing)
            java.write_text("class Pricing { static void quote() {} }")
            go.write_text("package pricing\nfunc Quote() {}\n")
            self.assertEqual(reports(), missing)

            hidden.rename(orders / "pricing")
            for report in reports():
                self.assertEqual(report, {"count": 0, "samples": [], "truncated": False})

    @unittest.skipUnless(INSTALLED, "Requires TypeScript compiler and grammar")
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
            java = hidden / "Secret.java"
            go = hidden / "secret.go"
            java.write_text("class Secret { void f() {\n" + "secret();\n" * 30 + "} }")
            go.write_text("package hidden\nfunc f() {\n" + "secret()\n" * 31 + "}")
            deleted = [hidden / "Old.java", hidden / "old.go"]
            deleted[0].write_text("class Old { void f() { obsolete(); } }")
            deleted[1].write_text("package hidden\nfunc old() { obsolete() }")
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
            for file in deleted:
                file.unlink()
            java.write_text(java.read_text().replace("secret()", "changed()"))
            go.write_text(go.read_text().replace("secret()", "changed()"))
            commit(hidden)
            delta = engine.index(db, root, **opts)
            self.assertEqual(delta, {"reindexed": 2, "removed": 2, "errors": []})
            full = graph.run(db, "index_status")
            self.assertTrue(full["truncated"])
            for language, total, start in (("java", 31, 2), ("go", 32, 3)):
                gaps = full[language + "_unresolved_calls"]
                self.assertEqual(gaps["count"], total)
                self.assertTrue(gaps["truncated"])
                self.assertEqual([s["name"] for s in gaps["samples"]], ["changed"] * 25)
                self.assertEqual([s["line"] for s in gaps["samples"]], list(range(start, start + 25)))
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
                "call_gaps",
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
            self.assertFalse(status["truncated"])
            for language, name in (("java", "send"), ("go", "Get")):
                gaps = status[language + "_unresolved_calls"]
                self.assertEqual(gaps["count"], 1)
                self.assertFalse(gaps["truncated"])
                self.assertEqual([s["name"] for s in gaps["samples"]], [name])
                self.assertTrue(gaps["samples"][0]["path"].startswith("orders/"))
            self.assertEqual(status["typescript_unresolved_calls"], full["typescript_unresolved_calls"])


class StatusTest(unittest.TestCase):
    def test_reject_mixed_compiler_input_before_resolution(self):
        for suffix in (".java", ".go"):
            for other in ("internal/", ""):
                files = {"orders/Client" + suffix: b"", other + "Pricing" + suffix: b""}
                analyze = Mock()
                with self.assertRaisesRegex(ValueError, "multiple compilation units"):
                    engine.store_compiled(None, files, analyze)
                analyze.assert_not_called()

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
            self.assertIsNone(status["java_unresolved_calls"])
            self.assertIsNone(status["go_unresolved_calls"])
            self.assertEqual(status["files"], 1)
            self.assertEqual(status["parse_errors"], 1)
            self.assertEqual(status["error_samples"][0]["path"], "orders/bad.py")
            self.assertEqual(status["mode"], "filesystem")
            self.assertTrue(status["last_completed_refresh"])
            self.assertFalse(status["truncated"])
            params["arguments"] = {"allow": ["hidden"]}
            self.assertTrue(engine.dispatch(db, req)["result"]["isError"])
