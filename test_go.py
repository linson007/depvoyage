import importlib.util
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import go_analysis
import graph

INSTALLED = shutil.which("go") and importlib.util.find_spec("tree_sitter_go")


@unittest.skipUnless(INSTALLED, "Requires Go and optional grammars")
class GoTests(unittest.TestCase):
    def test_cross_package_resolution(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "shop"
            (folder / "price").mkdir(parents=True)
            mod = folder / "go.mod"
            mod.write_text("module example.local/shop\n")
            (folder / "api.go").write_text("""package shop
import p "example.local/shop/price"
func Ship(units int) int {return p.Convert(units)}
""")
            (folder / "price/lib.go").write_text("""package price
func Convert(count int) int {return count*2}
""")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertEqual(engine.index(db, root, go=True)["errors"], [])
            caller = "go:shop/api.go.Ship"
            target = "go:shop/price/lib.go.Convert"

            def link():
                return graph.run(db, "find_path", node=caller, end=target, direction="forward")

            result = link()
            self.assertTrue(result["path_found"])
            self.assertEqual(result["evidence"][0]["line"], 3)
            self.assertTrue(
                graph.run(
                    db,
                    "find_path",
                    node="value:" + caller + ":units",
                    end="return:" + caller,
                    direction="forward",
                )["path_found"]
            )
            with patch.object(go_analysis, "compile_files", side_effect=AssertionError):
                self.assertEqual(engine.index(db, root, go=True)["reindexed"], 0)
            mod.write_text("module another.example/shop\n")
            self.assertEqual(engine.index(db, root, go=True)["reindexed"], 3)
            self.assertFalse(link()["path_found"])
