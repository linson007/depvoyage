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
            def gap_lines():
                report = graph.run(db, "index_status")["go_unresolved_calls"]
                return [site["line"] for site in report["samples"]]

            self.assertEqual(gap_lines(), [8])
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
            self.assertEqual(gap_lines(), [4, 8])
            refreshed = facts(db)
            self.assertFalse(any(caller in src or caller in dst for _, src, _, dst, _ in refreshed))
            fresh = sqlite3.connect(":memory:")
            self.addCleanup(fresh.close)
            self.assertEqual(engine.index(fresh, root, go=True)["errors"], [])
            self.assertEqual(refreshed, facts(fresh))
            lib.write_text(generic)
            self.assertEqual(engine.index(db, root, go=True)["errors"], [])
            self.assertEqual(facts(db), original)
            self.assertEqual(gap_lines(), [8])

    def test_carriage_return_does_not_end_go_comment(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "client.go"
            active = (
                b"package client\r\nfunc send() {}\nfunc run() {\n"
                b"// disabled\nsend(); hidden()\r\n"
                b"send();\r\tvisible()\n}\n"
            )
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)

            def calls(data):
                source.write_bytes(data)
                self.assertEqual(engine.index(db, root, go=True)["errors"], [])
                return db.execute(
                    "SELECT line FROM edges WHERE rel='go_calls' ORDER BY line"
                ).fetchall()

            self.assertEqual(calls(active), [(5,), (6,)])
            self.assertEqual(calls(active.replace(b"disabled\n", b"disabled\r")), [(6,)])
            report = graph.run(db, "index_status")["go_unresolved_calls"]
            self.assertEqual(report["count"], 1)
            site = report["samples"][0]
            self.assertEqual((site["name"], site["line"], site["column"]), ("visible", 7, 2))
            ref = {key: site[key] for key in ("path", "line", "digest")}
            self.assertIn("visible()", graph.run(db, "get_evidence", **ref)["untrusted_excerpt"])

    def test_gap_sites_and_evidence(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            caller = root / "client.go"
            caller.write_bytes(b"""package client
import p "absent.local/api"
type Size int
func run() int {\r\tp.Send(); p.Send()\r
    _ = Size(len(make([]byte, 3)))
    return p.Wrap(p.Read())
}
""")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertFalse(engine.index(db, root, go=True)["errors"])
            status = graph.run(db, "index_status")
            report = status["go_unresolved_calls"]
            self.assertEqual(report["count"], 4)
            self.assertEqual(status["unresolved_targets"], 0)
            self.assertEqual(status["parse_errors"], 0)
            self.assertEqual(
                [(s["name"], s["line"], s["column"]) for s in report["samples"]],
                [("Send", 5, 2), ("Send", 5, 12), ("Wrap", 7, 12), ("Read", 7, 19)],
            )
            ref = {key: report["samples"][0][key] for key in ("path", "line", "digest")}
            self.assertIn("p.Send()", graph.run(db, "get_evidence", **ref)["untrusted_excerpt"])
            caller.write_text("package client\nfunc run() {}")
            engine.index(db, root, go=True)
            self.assertEqual(graph.run(db, "index_status")["go_unresolved_calls"]["count"], 0)
            with self.assertRaises(ValueError):
                graph.run(db, "get_evidence", **ref)

    def test_method_expression_skips_explicit_receiver(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            source = root / "client.go"
            code = """package client
type Sender struct{}
func (s Sender) Send(payload int) {}
func run(s Sender, first, second int) {
    (Sender.Send)(s, first)
    (s.Send)(second)
}
"""
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)

            def flows(text):
                source.write_text(text)
                self.assertEqual(engine.index(db, root, go=True)["errors"], [])
                return db.execute(
                    "SELECT src, line FROM edges WHERE rel='go_flows' AND dst=? ORDER BY line",
                    ("value:go:client.go.Sender.Send:payload",),
                ).fetchall()

            bound = ("value:go:client.go.run:second", 6)
            self.assertEqual(flows(code), [("value:go:client.go.run:first", 5), bound])
            dynamic = code.replace("(Sender.Send)(s, first)", "send := Sender.Send; send(s, first)")
            self.assertEqual(flows(dynamic), [bound])
