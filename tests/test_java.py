import importlib.util
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, graph, java_analysis

INSTALLED = shutil.which("java") and shutil.which("javac") and importlib.util.find_spec("tree_sitter_java")


@unittest.skipUnless(INSTALLED, "Requires JDK 17+ and optional grammars")
class JavacTests(unittest.TestCase):
    def test_overloads_and_flow(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            folder = root / "backend"
            folder.mkdir()
            (folder / "Api.java").write_text("""package example;
class Api {
    int submit(int units) {
        return Pricing.convert(units);
    }
}""")
            helper = folder / "Pricing.java"
            helper.write_text("""package example;
class Pricing {
    static int convert(int count) { return count*2; }
    static String convert(String count) { return count; }
}""")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertFalse(engine.index(db, root, java=True)["errors"])
            caller = "java:backend/Api.java.Api.submit"
            target = "java:backend/Pricing.java.Pricing.convert(int)"

            def links():
                return graph.run(db, "expand_node", node=caller, direction="forward")["evidence"]

            self.assertEqual([item["target"] for item in links()], [target])
            self.assertEqual(links()[0]["line"], 4)
            path = graph.run(
                db,
                "find_path",
                node="value:" + caller + ":units",
                end="return:" + caller,
                direction="forward",
            )
            self.assertTrue(path["path_found"])
            self.assertEqual(
                [f["relation"] for f in path["evidence"]], ["java_flows", "java_flows", "java_returns"]
            )
            with patch.object(java_analysis, "compile_files", side_effect=AssertionError):
                engine.index(db, root, java=True)
            def gaps():
                return graph.run(db, "index_status")["java_unresolved_calls"]

            self.assertEqual(gaps()["count"], 0)
            helper.write_text("package example; class Pricing { static native int convert(int n); }")
            engine.index(db, root, java=True)
            # A declaration without a body still connects its callers.
            self.assertEqual([f["target"] for f in links()], ["java:backend/Pricing.java.Pricing.convert"])
            self.assertEqual(gaps()["count"], 0)
            helper.unlink()
            engine.index(db, root, java=True)
            self.assertEqual(gaps()["samples"][0]["reason"], "no_declaration")
            self.assertEqual(links(), [])

    def test_gap_sites_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            caller = root / "Client.java"
            caller.write_bytes(b"""class Client {
    Client() { super(); }
    int run() {\r\tMissing.send(); Missing.send();\r
        return Missing.wrap(Missing.read());
    }
}""")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertFalse(engine.index(db, root, java=True)["errors"])
            status = graph.run(db, "index_status")
            report = status["java_unresolved_calls"]
            self.assertEqual(report["count"], 4)
            self.assertEqual(status["unresolved_targets"], 0)
            self.assertEqual(status["parse_errors"], 0)
            self.assertEqual(
                [(s["name"], s["line"], s["column"]) for s in report["samples"]],
                [("send", 4, 2), ("send", 4, 18), ("wrap", 5, 16), ("read", 5, 29)],
            )
            ref = {key: report["samples"][0][key] for key in ("path", "line", "digest")}
            self.assertIn("Missing.send()", graph.run(db, "get_evidence", **ref)["untrusted_excerpt"])
            caller.write_text("class Client { void run() {} }")
            engine.index(db, root, java=True)
            self.assertEqual(graph.run(db, "index_status")["java_unresolved_calls"]["count"], 0)
            with self.assertRaises(ValueError):
                graph.run(db, "get_evidence", **ref)
