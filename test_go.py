import hashlib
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

    def test_alias_switches_between_concrete_and_interface_dispatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repos"
            shop = root / "shop"
            sibling = root / "sibling"
            shop.mkdir(parents=True)
            sibling.mkdir()
            (shop / "rates.go").write_text("""package rates
type Rate interface { Price(int) int }
type Retail struct{}
type Wholesale struct{}
func (Retail) Price(count int) int { return count * 2 }
func (Wholesale) Price(quantity int) int { return quantity }
""")
            api = shop / "api.go"
            api.write_text("""package rates
func Quote(rate Selected, units int) int {
    return rate.Price(units)
}
""")
            other = sibling / "api.go"
            other.write_text("""package rates
func Price(n int) int { return n }
func Quote(n int) int { return Price(n) }
func Dynamic(f func()) { f() }
""")
            database = Path(tmp) / "index.db"
            db = sqlite3.connect(database)
            self.addCleanup(db.close)

            def scoped(folder):
                view = sqlite3.connect(database)
                self.addCleanup(view.close)
                graph.restrict(view, [folder])
                return view

            def snapshot(conn):
                return {
                    table: sorted(conn.execute("SELECT * FROM " + table))
                    for table in ("files", "edges", "words", "bindings", "regions",
                                  "concepts", "call_gaps", "excerpts")
                }

            def check_paths(conn, src, dst, relations):
                for direction, start, end in (("forward", src, dst), ("backward", dst, src)):
                    path = graph.run(conn, "find_path", node=start, end=end, direction=direction)
                    self.assertEqual(path["path_found"], bool(relations), (direction, src, dst))
                    expected = relations if direction == "forward" else relations[::-1]
                    self.assertEqual([e["relation"] for e in path["evidence"]], expected)
                    if len(expected) == 1:
                        self.assertEqual({k: path["evidence"][0][k] for k in ref}, ref)

            caller = "go:shop/api.go.Quote"
            ref = dict(
                path="shop/api.go", line=3, digest=hashlib.sha256(api.read_bytes()).hexdigest()
            )
            hidden = dict(
                path="sibling/api.go", line=4, digest=hashlib.sha256(other.read_bytes()).hexdigest()
            )
            baseline = None
            for selected in ("Retail", "Rate", "Wholesale"):
                with self.subTest(selected=selected):
                    (shop / "alias.go").write_text(f"package rates\ntype Selected = {selected}\n")
                    result = engine.index(db, root, go=True)
                    self.assertEqual(result["errors"], [])
                    self.assertEqual(result["reindexed"], 4 if baseline is None else 3)
                    if baseline is None:
                        visible = scoped("shop")
                        neighbor = scoped("sibling")
                        baseline = snapshot(neighbor)
                        self.assertTrue(any(row[2] == "go_calls" for row in baseline["edges"]))
                        evidence = graph.run(neighbor, "get_evidence", **hidden)
                        self.assertIn("f()", evidence["untrusted_excerpt"])
                    self.assertEqual(snapshot(neighbor), baseline)
                    self.assertEqual(graph.run(neighbor, "index_status")["go_unresolved_calls"]["count"], 1)
                    with self.assertRaises(ValueError):
                        graph.run(visible, "get_evidence", **hidden)

                    report = graph.run(visible, "index_status")["go_unresolved_calls"]
                    samples = []
                    if selected == "Rate":
                        samples.append(dict(ref, column=12, name="Price", reason="no_body"))
                    self.assertEqual(report, dict(count=len(samples), samples=samples, truncated=False))
                    evidence = graph.run(visible, "get_evidence", **ref)
                    self.assertIn("return rate.Price(units)", evidence["untrusted_excerpt"])

                    expected = []
                    for receiver, param in (("Retail", "count"), ("Wholesale", "quantity")):
                        target = f"go:shop/rates.go.{receiver}.Price"
                        for src, rel, dst in (
                            (caller, "go_calls", target),
                            (f"value:{caller}:units", "go_flows", f"value:{target}:{param}"),
                            (f"return:{target}", "go_returns", f"return:{caller}"),
                        ):
                            if receiver == selected:
                                expected.append((src, rel, dst, 3))
                            check_paths(visible, src, dst, [rel] if receiver == selected else [])
                    chain = ["go_flows", "go_flows", "go_returns"]
                    check_paths(
                        visible, f"value:{caller}:units", f"return:{caller}",
                        chain if selected != "Rate" else [],
                    )
                    actual = visible.execute(
                        "SELECT src, rel, dst, line FROM edges WHERE path=? AND rel GLOB 'go_*'",
                        (ref["path"],),
                    )
                    self.assertCountEqual(actual, expected)

                    fresh = sqlite3.connect(":memory:")
                    self.addCleanup(fresh.close)
                    self.assertEqual(engine.index(fresh, root, go=True)["errors"], [])
                    self.assertEqual(snapshot(db), snapshot(fresh))
                    with patch.object(go_analysis, "compile_files", side_effect=AssertionError):
                        self.assertEqual(engine.index(db, root, go=True)["reindexed"], 0)
                    self.assertEqual(snapshot(db), snapshot(fresh))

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
