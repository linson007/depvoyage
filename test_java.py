import importlib.util
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import graph
import java_analysis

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
            helper.unlink()
            engine.index(db, root, java=True)
            self.assertEqual(links(), [])
