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

    def test_explicit_type_arguments_and_indexed_functions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "shop"
            (folder / "price").mkdir(parents=True)
            (folder / "go.mod").write_text("module example.local/shop\n")
            (folder / "api.go").write_text("""package shop
import p "example.local/shop/price"
func Ship(units int) int {
    return p.Convert[p.Key](units)
}
func First[A, B any](a A, b B) A { return a }
func Quote(n int) int { return First[int, string](n, "USD") }
func Dynamic(First []func(int) int, i, n int) int { return First[i](n) }
""")
            lib = folder / "price/lib.go"
            generic = """package price
type Key = int
func Convert[T any](count T) T { return count }
"""
            lib.write_text(generic)
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            caller = "go:shop/api.go.Ship"
            target = "go:shop/price/lib.go.Convert"

            def facts(conn):
                return conn.execute(
                    "SELECT path, src, rel, dst, line FROM edges WHERE rel GLOB 'go_*' "
                    "ORDER BY path, src, rel, dst, line"
                ).fetchall()

            def link():
                return graph.run(db, "find_path", node=caller, end=target, direction="forward")

            self.assertEqual(engine.index(db, root, go=True)["errors"], [])
            original = facts(db)
            result = link()
            self.assertTrue(result["path_found"])
            self.assertEqual(result["evidence"][0]["line"], 4)
            api = "shop/api.go"
            self.assertIn((api, caller, "go_calls", target, 4), original)
            self.assertIn(
                (api, f"value:{caller}:units", "go_flows", f"value:{target}:count", 4), original
            )
            self.assertIn(
                (api, f"return:{target}", "go_returns", f"return:{caller}", 4), original
            )
            self.assertIn((api, f"go:{api}.Quote", "go_calls", f"go:{api}.First", 7), original)
            self.assertFalse(any(".Dynamic" in src or ".Dynamic" in dst for _, src, _, dst, _ in original))

            # Identical caller syntax now indexes a table of functions.
            lib.write_text("""package price
const Key = 0
func identity(count int) int { return count }
var Convert = []func(int) int{identity}
""")
            self.assertEqual(engine.index(db, root, go=True)["errors"], [])
            self.assertFalse(link()["path_found"])
            refreshed = facts(db)
            self.assertFalse(any(caller in src or caller in dst for _, src, _, dst, _ in refreshed))
            fresh = sqlite3.connect(":memory:")
            self.addCleanup(fresh.close)
            self.assertEqual(engine.index(fresh, root, go=True)["errors"], [])
            self.assertEqual(refreshed, facts(fresh))
            lib.write_text(generic)
            self.assertEqual(engine.index(db, root, go=True)["errors"], [])
            self.assertEqual(facts(db), original)
