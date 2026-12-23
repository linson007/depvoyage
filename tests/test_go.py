import hashlib
import importlib.util
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, go_analysis, graph

INSTALLED = shutil.which("go") and importlib.util.find_spec("tree_sitter_go")


@unittest.skipUnless(INSTALLED, "Requires Go and optional grammars")
class GoTests(unittest.TestCase):
    def test_refresh_previous_go_analyzer(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "api.go").write_text("""package shop
func Choose(x, y int, flag bool) int {
    a, b := x, y
    if flag { a, b = x, y } else { a, b = y, x }
    _ = b
    return a
}
""")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertFalse(engine.index(db, root, go=True)["errors"])
            # Simulate an older snapshot with no branch facts and unchanged source.
            with db:
                db.execute("UPDATE metadata SET value=substr(value, 1, instr(value, ':go')) || 'go4' "
                           "WHERE key='extractors'")
                db.execute("DELETE FROM edges WHERE rel='go_flows'")
            self.assertEqual(engine.index(db, root, go=True)["reindexed"], 1)
            self.assertTrue(db.execute("SELECT 1 FROM edges WHERE rel='go_flows' AND line=4").fetchone())
            self.assertEqual(engine.index(db, root, go=True)["reindexed"], 0)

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

    def scoped(self, database, folder):
        view = sqlite3.connect(database)
        self.addCleanup(view.close)
        graph.restrict(view, [folder])
        return view

    def snapshot(self, conn):
        return {
            table: sorted(conn.execute("SELECT * FROM " + table))
            for table in ("files", "edges", "words", "bindings", "regions",
                          "concepts", "call_gaps", "excerpts")
        }

    def check_paths(self, conn, ref, src, dst, relations, *, hops=None):
        for direction, start, end in (("forward", src, dst), ("backward", dst, src)):
            path = graph.run(conn, "find_path", node=start, end=end, direction=direction)
            self.assertEqual(path["path_found"], bool(relations), (direction, src, dst))
            expected = relations if direction == "forward" else relations[::-1]
            self.assertEqual([e["relation"] for e in path["evidence"]], expected)
            if hops:
                ordered = hops if direction == "forward" else hops[::-1]
                self.assertEqual(len(path["evidence"]), len(ordered))
                for edge, (source, target, line) in zip(path["evidence"], ordered):
                    self.assertEqual((edge["source"], edge["target"]), (source, target))
                    self.assertEqual({k: edge[k] for k in ref}, dict(ref, line=line))
            # The first and last edges of the flow chain are at the caller.
            if expected:
                evidence = path["evidence"]
                for edge in (evidence[0], evidence[-1]):
                    self.assertEqual({k: edge[k] for k in ref}, ref)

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
                        visible = self.scoped(database, "shop")
                        neighbor = self.scoped(database, "sibling")
                        baseline = self.snapshot(neighbor)
                        self.assertTrue(any(row[2] == "go_calls" for row in baseline["edges"]))
                        evidence = graph.run(neighbor, "get_evidence", **hidden)
                        self.assertIn("f()", evidence["untrusted_excerpt"])
                    self.assertEqual(self.snapshot(neighbor), baseline)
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
                            self.check_paths(visible, ref, src, dst, [rel] if receiver == selected else [])
                    chain = ["go_flows", "go_flows", "go_returns"]
                    self.check_paths(
                        visible, ref, f"value:{caller}:units", f"return:{caller}",
                        chain if selected != "Rate" else [],
                    )
                    actual = visible.execute(
                        "SELECT src, rel, dst, line FROM edges WHERE path=? AND rel GLOB 'go_*'",
                        (ref["path"],),
                    )
                    self.assertCountEqual(actual, expected)

                    self.check_rebuild(db, root)

    def check_rebuild(self, db, root):
        fresh = sqlite3.connect(":memory:")
        self.addCleanup(fresh.close)
        self.assertEqual(engine.index(fresh, root, go=True)["errors"], [])
        self.assertEqual(self.snapshot(db), self.snapshot(fresh))
        with patch.object(go_analysis, "compile_files", side_effect=AssertionError):
            self.assertEqual(engine.index(db, root, go=True)["reindexed"], 0)
        self.assertEqual(self.snapshot(db), self.snapshot(fresh))

    def test_promoted_methods_across_embedding_edits(self):
        self.check_promotion_edits([
            ("Retail", "Retail"), ("Pricing", None), ("Wholesale", "Wholesale"),
        ], reason="no_body")

    def test_imported_promotion_across_embedding_edits(self):
        self.check_promotion_edits([
            ("pricing.Retail", "Retail"),
            ("pricing.Pricing", None),
            ("pricing.Wholesale", "Wholesale"),
        ], imported=True, reason="no_body", prefix="/*😀*/ ", column=19)

    def test_ambiguous_promotion_across_embedding_edits(self):
        # The emoji occupies two UTF-16 units, four UTF-8 bytes and one code point.
        self.check_promotion_edits([
            ("Retail", "Retail"), ("Retail; Wholesale", None), ("Wholesale", "Wholesale"),
        ], reason="no_declaration", prefix="/*😀*/ ", column=19)

    def test_shallower_promotion_across_embedding_edits(self):
        self.check_promotion_edits([
            ("Intermediate", "Retail"),
            ("Intermediate; Wholesale", "Wholesale"),
            ("Intermediate", "Retail"),
        ], declarations="type Intermediate struct { Retail }\n")

    def setup_shop_rates(self, shop, methods, imported):
        shop_batch = {"shop/api.go", "shop/rates.go"}
        method_file = "shop/rates.go"
        wrapper_header = "package rates" + methods
        if imported:
            (shop / "go.mod").write_text("module example.local/shop\n")
            (shop / "pricing").mkdir()
            method_file = "shop/pricing/rates.go"
            (shop / "pricing/rates.go").write_text("package pricing" + methods)
            shop_batch.update({"shop/go.mod", method_file})
            wrapper_header = 'package rates\nimport "example.local/shop/pricing"\n'
        return shop_batch, method_file, wrapper_header

    def check_promotion_edits(self, states, *, declarations="", imported=False,
                              reason=None, prefix="", column=12):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repos"
            shop = root / "shop"
            sibling = root / "sibling"
            shop.mkdir(parents=True)
            sibling.mkdir()
            methods = """
type Rate interface { Price(int, int) int }
type Pricing interface { Rate }
type Retail struct{}
type Wholesale struct{}
func (Retail) Price(count, fee int) int { return count + fee }
func (Wholesale) Price(quantity, tax int) int { return quantity + tax }
"""
            rates = "package rates" + methods
            shop_batch, method_file, wrapper_header = self.setup_shop_rates(shop, methods, imported)
            wrapper_header += declarations
            api = shop / "api.go"
            api.write_text(f"""package rates
func Bound(w Wrapper, units, extra int) int {{
    {prefix}return w.Price(units, extra)
}}
func Expression(w Wrapper, units, extra int) int {{
    {prefix}return (Wrapper.Price)(w, units, extra)
}}
""")
            digest = hashlib.sha256(api.read_bytes()).hexdigest()
            sites = [("Bound", 3, "w.Price(units, extra)"),
                     ("Expression", 6, "(Wrapper.Price)(w, units, extra)")]
            (sibling / "rates.go").write_text(rates)
            other = sibling / "api.go"
            other.write_text("""package rates
func Bound(w Retail) int { return w.Price(1, 2) }
func Expression(w Wholesale) int { return w.Price(3, 4) }
func Dynamic(w Pricing) int { return w.Price(5, 6) }
""")
            hidden = dict(path="sibling/api.go", line=4,
                          digest=hashlib.sha256(other.read_bytes()).hexdigest())
            database = Path(tmp) / "index.db"
            db = sqlite3.connect(database)
            self.addCleanup(db.close)
            baseline = None
            for step, (embedded, selected) in enumerate(states):
                with self.subTest(step=step, embedded=embedded):
                    wrapper = f"type Wrapper struct {{ {embedded} }}\n"
                    (shop / "rates.go").write_text(wrapper_header + wrapper)
                    with patch.object(
                        go_analysis, "compile_files", wraps=go_analysis.compile_files
                    ) as compile_go:
                        result = engine.index(db, root, go=True)
                    self.assertEqual(result["errors"], [])
                    batches = [shop_batch]
                    if baseline is None:
                        batches.append({"sibling/api.go", "sibling/rates.go"})
                        visible = self.scoped(database, "shop")
                        neighbor = self.scoped(database, "sibling")
                        baseline = self.snapshot(neighbor)
                    self.assertCountEqual([set(c.args[0]) for c in compile_go.call_args_list], batches)
                    self.assertEqual(result["reindexed"], sum(map(len, batches)))
                    self.assertEqual(self.snapshot(neighbor), baseline)
                    self.assertCountEqual(
                        neighbor.execute("SELECT src, dst FROM edges WHERE rel='go_calls'"),
                        [("go:sibling/api.go.Bound", "go:sibling/rates.go.Retail.Price"),
                         ("go:sibling/api.go.Expression", "go:sibling/rates.go.Wholesale.Price")],
                    )
                    sample = dict(hidden, column=38, name="Price", reason="no_body")
                    self.assertEqual(graph.run(neighbor, "index_status")["go_unresolved_calls"],
                                     dict(count=1, samples=[sample], truncated=False))
                    evidence = graph.run(neighbor, "get_evidence", **hidden)
                    self.assertIn("w.Price(5, 6)", evidence["untrusted_excerpt"])
                    with self.assertRaises(ValueError):
                        graph.run(visible, "get_evidence", **hidden)

                    expected = []
                    samples = []
                    for name, line, call in sites:
                        ref = dict(path="shop/api.go", line=line, digest=digest)
                        with self.assertRaises(ValueError):
                            graph.run(neighbor, "get_evidence", **ref)
                        if selected is None:
                            samples.append(dict(ref, column=column, name="Price", reason=reason))
                        excerpt = graph.run(visible, "get_evidence", **ref)["untrusted_excerpt"]
                        self.assertIn(prefix + "return " + call, excerpt)
                        caller = f"go:shop/api.go.{name}"
                        for receiver, first, second in (("Retail", "count", "fee"),
                                                        ("Wholesale", "quantity", "tax")):
                            target = f"go:{method_file}.{receiver}.Price"
                            for src, rel, dst in (
                                (caller, "go_calls", target),
                                (f"value:{caller}:units", "go_flows", f"value:{target}:{first}"),
                                (f"value:{caller}:extra", "go_flows", f"value:{target}:{second}"),
                                (f"return:{target}", "go_returns", f"return:{caller}"),
                            ):
                                if receiver == selected:
                                    expected.append((src, rel, dst, line))
                                self.check_paths(visible, ref, src, dst, [rel] if receiver == selected else [])
                        for arg in ("units", "extra"):
                            chain = ["go_flows", "go_flows", "go_returns"]
                            self.check_paths(visible, ref, f"value:{caller}:{arg}", f"return:{caller}",
                                             [] if selected is None else chain)
                    self.assertEqual(graph.run(visible, "index_status")["go_unresolved_calls"],
                                     dict(count=len(samples), samples=samples, truncated=False))
                    self.assertCountEqual(visible.execute(
                        "SELECT src, rel, dst, line FROM edges WHERE path='shop/api.go' AND rel GLOB 'go_*'"
                    ), expected)
                    self.check_rebuild(db, root)

    def test_pointer_receiver_across_embedding_edits(self):
        self.check_pointer_edits(imported=False)

    def test_imported_pointer_receiver_across_embedding_edits(self):
        self.check_pointer_edits(imported=True)

    def test_nested_pointer_receiver_across_embedding_edits(self):
        self.check_pointer_edits(imported=False, intermediate="Intermediate")

    def test_imported_nested_pointer_receiver_across_embedding_edits(self):
        self.check_pointer_edits(imported=True, intermediate="Intermediate")

    def test_pointer_intermediate_across_embedding_edits(self):
        self.check_pointer_edits(imported=False, intermediate="*Intermediate")

    def test_imported_pointer_intermediate_across_embedding_edits(self):
        self.check_pointer_edits(imported=True, intermediate="*Intermediate")

    def test_ambiguous_pointer_intermediate(self):
        self.check_pointer_edits(imported=False, intermediate="*Intermediate", competing=True)

    def test_imported_ambiguous_pointer_intermediate(self):
        self.check_pointer_edits(imported=True, intermediate="*Intermediate", competing=True)

    def test_direct_method_over_ambiguous_pointer_promotions(self):
        self.check_pointer_edits(imported=False, direct_receivers=(None, "Wrapper", None))

    def test_direct_method_over_imported_ambiguous_pointer_promotions(self):
        self.check_pointer_edits(imported=True, direct_receivers=(None, "Wrapper", None))

    def test_pointer_method_over_ambiguous_pointer_promotions(self):
        self.check_pointer_edits(imported=False, direct_receivers=(None, "*Wrapper", None))

    def test_pointer_method_over_imported_ambiguous_pointer_promotions(self):
        self.check_pointer_edits(imported=True, direct_receivers=(None, "*Wrapper", None))

    def test_receiver_change_over_ambiguous_pointer_promotions(self):
        self.check_pointer_edits(imported=False, direct_receivers=("Wrapper", "*Wrapper", "Wrapper"))

    def test_receiver_change_over_imported_ambiguous_pointer_promotions(self):
        self.check_pointer_edits(imported=True, direct_receivers=("Wrapper", "*Wrapper", "Wrapper"))

    def test_bound_receiver_across_caller_edits(self):
        self.check_pointer_edits(imported=False, bound_receivers=("w", "makeWrapper()", "w"))

    def test_imported_bound_receiver_across_caller_edits(self):
        self.check_pointer_edits(imported=True, bound_receivers=("w", "makeWrapper()", "w"))

    def test_local_factory_receiver_across_caller_edits(self):
        self.check_pointer_edits(imported=False, bound_receivers=("makeWrapper()", "local", "makeWrapper()"))

    def test_imported_local_factory_receiver_across_caller_edits(self):
        self.check_pointer_edits(imported=True, bound_receivers=("makeWrapper()", "local", "makeWrapper()"))

    def test_indexed_receiver_across_caller_edits(self):
        self.check_pointer_edits(imported=False, bound_receivers=("[]Wrapper", "map[int]Wrapper", "[]Wrapper"))

    def test_imported_indexed_receiver_across_caller_edits(self):
        self.check_pointer_edits(imported=True, bound_receivers=("[]Wrapper", "map[int]Wrapper", "[]Wrapper"))

    def test_map_pointer_receiver_across_caller_edits(self):
        self.check_pointer_edits(
            imported=False, bound_receivers=("map[int]Wrapper", "map[int]*Wrapper", "map[int]Wrapper")
        )

    def test_imported_map_pointer_receiver_across_caller_edits(self):
        self.check_pointer_edits(
            imported=True, bound_receivers=("map[int]Wrapper", "map[int]*Wrapper", "map[int]Wrapper")
        )

    def test_map_lookup_local_across_caller_edits(self):
        self.check_pointer_edits(
            imported=False, bound_receivers=("map[int]Wrapper", "local := items[0]", "map[int]Wrapper")
        )

    def test_imported_map_lookup_local_across_caller_edits(self):
        self.check_pointer_edits(
            imported=True, bound_receivers=("map[int]Wrapper", "local := items[0]", "map[int]Wrapper")
        )

    def test_map_range_local_across_caller_edits(self):
        self.check_pointer_edits(
            imported=False, bound_receivers=("map[int]Wrapper", "range items", "map[int]Wrapper")
        )

    def test_imported_map_range_local_across_caller_edits(self):
        self.check_pointer_edits(
            imported=True, bound_receivers=("map[int]Wrapper", "range items", "map[int]Wrapper")
        )

    def test_map_range_factory_across_caller_edits(self):
        self.check_pointer_edits(
            imported=False, bound_receivers=("range items", "range makeItems(items)", "range items")
        )

    def test_imported_map_range_factory_across_caller_edits(self):
        self.check_pointer_edits(
            imported=True, bound_receivers=("range items", "range makeItems(items)", "range items")
        )

    # Each return expression is paired with its expected dependence on input.
    identity_map = ("input", True)
    constant_map = ("map[int]Wrapper{0: {}}", False)
    copied_map = ("map[int]Wrapper{0: input[0]}", True)
    factory_body_edits = (identity_map, constant_map, identity_map)
    factory_value_edits = (constant_map, copied_map, constant_map)

    def test_map_range_across_factory_body_edits(self):
        self.check_pointer_edits(imported=False, factory_returns=self.factory_body_edits)

    def test_imported_map_range_across_factory_body_edits(self):
        self.check_pointer_edits(imported=True, factory_returns=self.factory_body_edits)

    def test_map_range_across_factory_value_edits(self):
        self.check_pointer_edits(imported=False, factory_returns=self.factory_value_edits)

    def test_imported_map_range_across_factory_value_edits(self):
        self.check_pointer_edits(imported=True, factory_returns=self.factory_value_edits)

    # Initializer, overwrite before return, expected input dependence.
    empty_local = ("Wrapper{}", "", False)
    input_local = ("input[0]", "", True)
    factory_local_edits = (empty_local, input_local, empty_local)
    overwrite_edits = (input_local, ("input[0]", "    copied = Wrapper{}\n", False), input_local)

    def test_map_range_across_factory_overwrite(self):
        self.check_pointer_edits(imported=False, factory_locals=self.overwrite_edits)

    def test_imported_map_range_across_factory_overwrite(self):
        self.check_pointer_edits(imported=True, factory_locals=self.overwrite_edits)

    branch_overwrite = """    if len(input) > 0 {
        copied = Wrapper{}
    } else {
        copied = Wrapper{}
    }
"""
    branch_edits = (input_local, ("input[0]", branch_overwrite, False), input_local)

    def test_map_range_across_factory_branch_overwrite(self):
        self.check_pointer_edits(imported=False, factory_locals=self.branch_edits)

    def test_imported_map_range_across_factory_branch_overwrite(self):
        self.check_pointer_edits(imported=True, factory_locals=self.branch_edits)

    consumed_arms = """    if len(input) > 0 {
        copied = input[0]
        left := copied
        _ = left
        copied = Wrapper{}
    } else {
        copied = input[1]
        right := copied
        _ = right
        copied = Wrapper{}
    }
"""
    consumed_edits = (input_local, ("input[0]", consumed_arms, False), input_local)

    def test_map_range_consumed_factory_writes(self):
        self.check_pointer_edits(imported=False, factory_locals=self.consumed_edits)

    def test_imported_map_range_consumed_factory_writes(self):
        self.check_pointer_edits(imported=True, factory_locals=self.consumed_edits)

    shadow_guard = """    if copied := copied; copied == (Wrapper{}) {
        copied = Wrapper{}
    } else {
        copied = Wrapper{}
    }
"""
    outer_guard = shadow_guard.replace("copied := copied; copied", "chosen := copied; chosen")
    initializer_edits = (
        ("input[0]", shadow_guard, True),
        ("input[0]", outer_guard, False),
        ("input[0]", shadow_guard, True),
    )

    def test_map_range_factory_initializer(self):
        self.check_pointer_edits(imported=False, factory_locals=self.initializer_edits)

    def test_imported_map_range_factory_initializer(self):
        self.check_pointer_edits(imported=True, factory_locals=self.initializer_edits)

    multi_shadow_guard = "    fallback := Wrapper{}\n" + shadow_guard.replace(
        "copied := copied; copied == (Wrapper{})", "copied, alt := copied, fallback; copied == alt"
    )
    multi_outer_guard = multi_shadow_guard.replace(
        "copied, alt := copied, fallback; copied", "chosen, alt := copied, fallback; chosen"
    )
    multi_initializer_edits = (
        ("input[0]", multi_shadow_guard, True),
        ("input[0]", multi_outer_guard, False),
        ("input[0]", multi_shadow_guard, True),
    )

    def test_map_range_factory_multi_initializer(self):
        self.check_pointer_edits(imported=False, factory_locals=self.multi_initializer_edits)

    def test_imported_map_range_factory_multi_initializer(self):
        self.check_pointer_edits(imported=True, factory_locals=self.multi_initializer_edits)

    def test_function_literal_overwrite(self):
        source = """package rates
func choose(input func(), flag bool) func() {
    x := input
    %s
    return x
}
"""
        prefix = "value:go:api.go.choose:"
        for statement, retain in (
            ("x = func() {}", False),
            ("if flag { x = func() {} } else { x = nil }", True),
        ):
            with self.subTest(statement=statement):
                edges = go_analysis.compile_files({"api.go": (source % statement).encode()})["api.go"]
                expected = [(prefix + "x", "go_flows", "return:go:api.go.choose", 5)]
                if retain:
                    expected.append((prefix + "input", "go_flows", prefix + "x", 3))
                self.assertCountEqual([e for e in edges if e[1] == "go_flows"], expected)

    def test_prior_closure_capture_preserves_arm_write(self):
        source = """package rates
func save(value int) {}
func choose(input, dead int, flag bool) int {
    x := 0
    y := 0
    read := func() { y := 1; save(y); save(x) }
    if flag {
        x = input
        y = dead
        read()
        x = 0
        y = 0
    } else {
        x = 1
        y = 1
    }
    return x + y
}
"""
        prefix = "value:go:api.go.choose:"
        for capture in (True, False):
            with self.subTest(capture=capture):
                code = source if capture else source.replace("save(x)", "x := 2; save(x)")
                edges = go_analysis.compile_files({"api.go": code.encode()})["api.go"]
                expected = [
                    (prefix + name, "go_flows", "return:go:api.go.choose", 17)
                    for name in ("x", "y")
                ]
                if capture:
                    expected.append((prefix + "input", "go_flows", prefix + "x", 8))
                self.assertCountEqual([e for e in edges if e[1] == "go_flows"], expected)

    def test_independent_arm_reads(self):
        source = """package rates
func choose(input, dead, left, right, a, b, last int, flag bool) int {
    x := input
    if flag {
        x = dead
        x = left
        first := x
        _ = first
        x = a
        inside := x
        _ = inside
    } else {
        before := x
        _ = before
        x = right
        second := x
        _ = second
        x = b
    }
    return x
}
"""
        prefix = "value:go:api.go.choose:"

        def flow(src, dst, line):
            return (prefix + src, "go_flows", prefix + dst, line)

        first, second, inside, final = (
            f"x@{source.index(site)}" for site in ("x = left", "x = right", "x = a", "if flag")
        )
        for replace in (False, True):
            with self.subTest(replace=replace):
                code = source.replace("    return", "    x = last\n    return") if replace else source
                edges = go_analysis.compile_files({"api.go": code.encode()})["api.go"]
                flows = [edge for edge in edges if edge[1] == "go_flows"]
                result = "return:go:api.go.choose"
                expected = [
                    flow("input", "x", 3), flow("x", "before", 13),
                    flow("left", first, 6), flow(first, "first", 7),
                    flow("right", second, 15), flow(second, "second", 16),
                    flow("a", inside, 9), flow(inside, "inside", 10),
                    (prefix + final, "go_flows", result, 21 if replace else 20),
                ]
                if replace:
                    expected.append(flow("last", final, 20))
                else:
                    expected.extend([flow("a", final, 9), flow("b", final, 18)])
                self.assertCountEqual(flows, expected)

    def test_reads_of_two_replaced_locals(self):
        source = """package rates
func save(value int) {}
func choose(input, left, right, a, b int, flag bool) int {
    x := input
    y := input
    if flag {
        x = left
        save(x)
        y = x
        x = a
    } else {
        x = right
        y = x
        x = b
    }
    return x + y
}
"""
        edges = go_analysis.compile_files({"api.go": source.encode()})["api.go"]
        prefix = "value:go:api.go.choose:"
        left, right = (prefix + f"x@{source.index(site)}" for site in ("x = left", "x = right"))
        self.assertCountEqual([e for e in edges if e[1] == "go_flows"], [
            (prefix + "left", "go_flows", left, 7),
            (left, "go_flows", "value:go:api.go.save:value", 8),
            (left, "go_flows", prefix + "y", 9),
            (prefix + "a", "go_flows", prefix + "x", 10),
            (prefix + "right", "go_flows", right, 12),
            (right, "go_flows", prefix + "y", 13),
            (prefix + "b", "go_flows", prefix + "x", 14),
            (prefix + "x", "go_flows", "return:go:api.go.choose", 16),
            (prefix + "y", "go_flows", "return:go:api.go.choose", 16),
        ])

    def test_exhaustive_local_writes(self):
        edges = go_analysis.compile_files({"api.go": b"""package rates
func choose(input, left, right int, flag bool) int {
    x := input
    if flag {
        x = left
    } else {
        x = right
    }
    return x
}
func save(value int) {}
func earlier(input, left, right int, flag bool) int {
    x := input
    save(x)
    if flag {
        x = left
    } else {
        x = right
    }
    return x
}
"""})["api.go"]
        for name, line in (("choose", 5), ("earlier", 16)):
            scope = f"go:api.go.{name}"
            prefix = f"value:{scope}:"
            flows = [edge for edge in edges if edge[0].startswith(prefix)]
            joined, = [dst for src, _, dst, _ in flows if src == prefix + "left"]
            expected = [
                (prefix + "left", "go_flows", joined, line),
                (prefix + "right", "go_flows", joined, line + 2),
                (joined, "go_flows", "return:" + scope, line + 4),
            ]
            if name == "earlier":
                self.assertNotEqual(joined, prefix + "x")
                expected.extend([
                    (prefix + "input", "go_flows", prefix + "x", 13),
                    (prefix + "x", "go_flows", "value:go:api.go.save:value", 14),
                ])
            self.assertCountEqual(flows, expected)

    def test_branch_guard_and_later_overwrite(self):
        edges = go_analysis.compile_files({"api.go": b"""package rates
func check(value int) bool { return value > 0 }
func choose(input, left, right, final int) int {
    x := input
    if check(x) { x = left } else { x = right }
    x = final
    return x
}
"""})["api.go"]
        prefix = "value:go:api.go.choose:"
        flows = [edge for edge in edges if edge[0].startswith(prefix)]
        last, = [dst for src, _, dst, _ in flows if src == prefix + "final"]
        self.assertNotEqual(last, prefix + "x")
        self.assertCountEqual(flows, [
            (prefix + "input", "go_flows", prefix + "x", 4),
            (prefix + "x", "go_flows", "value:go:api.go.check:value", 5),
            (prefix + "final", "go_flows", last, 6),
            (last, "go_flows", "return:go:api.go.choose", 7),
        ])

    def test_if_initializer_flows(self):
        source = b"""package rates
func check(value int) bool { return value > 0 }
func choose(input, mid, left, right int) int {
    x := input
    if saved := x; saved > 0 {
        x = mid
        seen := x
        _ = seen
        x = left
    } else {
        x = right
    }
    return x
}
func guard(input, left, right, final int, flag bool) int {
    x := input
    if ok := flag; ok && check(x) { x = left } else { x = right }
    x = final
    return x
}
func shadow(input, left, right int) int {
    x := input
    if x := x; x > 0 { x = left } else { x = right }
    return x
}
func unread(input int, flag bool) int {
    x := input
    if ok := flag; ok { x = 1; x = 2 } else { x = 3; x = 4 }
    return x
}
func multi(input, other, left, right int) int {
    x := input
    y := other
    if saved, n := x,
        y + 1; check(saved) {
        x = n
        y = left
    } else {
        x = right
        y = 0
    }
    return x + y
}
func mixed(input, other, left, right, final int) int {
    x := input
    y := other
    if ok, x := other > 0, x; ok && check(y) {
        x = left
        y = right
    } else {
        x = right
        y = left
    }
    y = final
    return x + y
}
func replaced(input int, flag bool) int {
    x := input
    if ok, n := flag, input; ok { x = n } else { x = 3 }
    return x
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]

        def check(name, flows):
            scope = "go:api.go." + name
            prefix = "value:" + scope + ":"
            expected = []
            for src, dst, line in flows:
                target = "return:" + scope if dst == "return" else prefix + dst
                if dst == "check":
                    target = "value:go:api.go.check:value"
                expected.append((prefix + src, "go_flows", target, line))
            self.assertCountEqual([e for e in edges if e[0].startswith(prefix)], expected)

        joined = f"x@{source.index(b'if saved')}"
        middle = f"x@{source.index(b'x = mid')}"
        check("choose", [
            ("input", "x", 4), ("x", "saved", 5),
            ("mid", middle, 6), (middle, "seen", 7),
            ("left", joined, 9), ("right", joined, 11), (joined, "return", 13),
        ])
        joined = f"x@{source.index(b'if ok')}"
        check("guard", [
            ("input", "x", 16), ("flag", "ok", 17), ("x", "check", 17),
            ("final", joined, 18), (joined, "return", 19),
        ])
        inner = f"x@{source.index(b'x := x')}"
        check("shadow", [
            ("input", "x", 22), ("x", inner, 23), ("left", inner, 23),
            ("right", inner, 23), ("x", "return", 24),
        ])
        check("unread", [("flag", "ok", 28), ("x", "return", 29)])

        branch = source.index(b"if saved, n")
        x, y = f"x@{branch}", f"y@{branch}"
        check("multi", [
            ("input", "x", 32), ("other", "y", 33),
            ("x", "saved", 34), ("y", "n", 35), ("saved", "check", 35),
            ("n", x, 36), ("left", y, 37), ("right", x, 39),
            (x, "return", 42), (y, "return", 42),
        ])
        inner = f"x@{source.index(b'x := other >')}"
        joined = f"y@{source.index(b'if ok, x')}"
        check("mixed", [
            ("input", "x", 45), ("other", "y", 46),
            ("other", "ok", 47), ("x", inner, 47), ("y", "check", 47),
            ("left", inner, 48), ("right", inner, 51),
            ("final", joined, 54), ("x", "return", 55), (joined, "return", 55),
        ])
        check("replaced", [
            ("flag", "ok", 59), ("input", "n", 59),
            ("n", "x", 59), ("x", "return", 60),
        ])

    def test_tuple_initializer(self):
        source = b"""package rates
func pair(flag bool, input int) (bool, int) {
    return flag,
        input
}
func guard(ok bool, prior int) bool { return ok }
func tuple(input int, flag bool) int {
    x := input
    y := input
    if ok, input := pair(flag, input); guard(ok, y) {
        x = input
        y = 1
    } else {
        x = 3
        y = 2
    }
    return x + y
}
"""
        caller, pair, guard = ("go:api.go." + name for name in ("tuple", "pair", "guard"))
        c, p, g = (f"value:{fn}:" for fn in (caller, pair, guard))
        inner = c + f"input@{source.index(b'input :=')}"
        joined = c + f"y@{source.index(b'if ok')}"
        self.assertCountEqual(go_analysis.compile_files({"api.go": source})["api.go"], [
            (p + "flag", "go_flows", f"return:{pair}:0", 3),
            (p + "input", "go_flows", f"return:{pair}:1", 4),
            (g + "ok", "go_flows", "return:" + guard, 6),
            (c + "input", "go_flows", c + "y", 9),
            (caller, "go_calls", pair, 10),
            (c + "flag", "go_flows", p + "flag", 10),
            (c + "input", "go_flows", p + "input", 10),
            (f"return:{pair}:0", "go_returns", c + "ok", 10),
            (f"return:{pair}:1", "go_returns", inner, 10),
            (caller, "go_calls", guard, 10),
            (c + "ok", "go_flows", g + "ok", 10),
            (c + "y", "go_flows", g + "prior", 10),
            (inner, "go_flows", c + "x", 11),
            (c + "x", "go_flows", "return:" + caller, 17),
            (joined, "go_flows", "return:" + caller, 17),
        ])

    def test_pair_return_alternatives(self):
        source = b"""package rates
func copyValue(v int) int { return v }
func pair(a, b int) (int, int) {
    _ = func() int { return b }
    if a > 0 { return copyValue(a), 0 }
    return 0, b
}
func use(a, b int) int {
    if left, right := pair(a, b); left > 0 { return left } else { return right }
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        pair = "go:api.go.pair"
        first, second = (f"return:{pair}:{i}" for i in range(2))
        self.assertCountEqual([e for e in edges if e[0].startswith("return:") or
                               e[2].startswith("return:" + pair)], [
            ("return:go:api.go.copyValue", "go_returns", first, 5),
            (f"value:{pair}:b", "go_flows", second, 6),
            (first, "go_returns", "value:go:api.go.use:left", 9),
            (second, "go_returns", "value:go:api.go.use:right", 9),
        ])

    def test_pair_forwarding_chain_and_mixed_returns(self):
        source = b"""package rates
func use(v int) int {
    if a, b := outer(v); a > 0 { return a } else { return b }
}
func outer(x int) (int, int) { return middle(x) }
func middle(y int) (int, int) {
    _ = func() (a, b int) { return }
    if y < 0 { return 0, y }
    return (
        leaf(y))
}
func leaf(z int) (int, int) { return z, 0 }
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        use, outer, middle, leaf = ("go:api.go." + n for n in ("use", "outer", "middle", "leaf"))
        expected = [
            (f"value:{leaf}:z", "go_flows", f"return:{leaf}:0", 12),
            (f"value:{middle}:y", "go_flows", f"return:{middle}:1", 8),
        ]
        for i, binding in enumerate(("a", "b")):
            expected.extend([
                (f"return:{leaf}:{i}", "go_returns", f"return:{middle}:{i}", 10),
                (f"return:{middle}:{i}", "go_returns", f"return:{outer}:{i}", 5),
                (f"return:{outer}:{i}", "go_returns", f"value:{use}:{binding}", 3),
            ])
        self.assertCountEqual([e for e in edges if e[1] == "go_returns" or
                               (e[2].startswith("return:") and e[2] != "return:" + use)], expected)

    def test_invalid_pair_forwarding_alternatives(self):
        source = """package rates
func external() (int, int)
func bare() (a, b int) { return }
func empty() (int, int) { panic(0) }
func valid() (int, int) { return 1, 2 }
func triple() (int, int, int) { return 0, 0, 0 }
func cycle() (int, int) { return mutual(1) }
"""
        cases = dict(mutual="return cycle()", recursive="return recursive(x)",
                     unknown="return missing()", indirect="f := valid; return f()",
                     bodyless="return external()", named="return bare()", noReturns="return empty()",
                     wrong="return triple()", lookup="return map[int]int{}[x]", naked="return")
        for name, alternative in cases.items():
            source += f"""func {name}(x int) (a, b int) {{
    if x > 0 {{ return x, 0 }}
    if x < 0 {{ return valid() }}
    {alternative}
}}
func use{name}(input int) int {{
    x := input
    if a, b := {name}(input); b > 0 {{ x = a }} else {{ x = 0 }}
    return x
}}
"""
        edges = go_analysis.compile_files({"api.go": source.encode()})["api.go"]
        self.assertEqual([e for e in edges if e[1] == "go_returns" or
                          (e[2].startswith("return:") and not e[2].startswith("return:go:api.go.use"))], [])
        for name in cases:
            caller = f"value:go:api.go.use{name}:"
            self.assertIn((caller + "input", "go_flows", caller + "x"), [e[:3] for e in edges])

    def test_body_short_declaration_positions(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func use(first, second int) int {
    { chosen := second; _ = chosen }
    chosen, spare := first,
        second
    left, right := (
        Pair(chosen))
    return left + right + spare
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        fn, pair = "go:api.go.use", "go:api.go.Pair"
        c = f"value:{fn}:"
        chosen = c + f"chosen@{source.index(b'chosen,')}"
        arg = f"value:{pair}:x"
        self.assertCountEqual(edges, [
            (arg, "go_flows", f"return:{pair}:0", 2),
            (c + "second", "go_flows", c + "chosen", 4),
            (c + "first", "go_flows", chosen, 5),
            (c + "second", "go_flows", c + "spare", 6),
            (fn, "go_calls", pair, 8),
            (chosen, "go_flows", arg, 8),
            (f"return:{pair}:0", "go_returns", c + "left", 8),
            (f"return:{pair}:1", "go_returns", c + "right", 8),
            *((c + name, "go_flows", "return:" + fn, 9) for name in ("left", "right", "spare")),
        ])

    def test_body_reassignments_after_unsupported_declarations(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func triple() (int, int, int) { return 0, 0, 0 }
func bare() (a, b int) { return }
func use(x, y int, m map[int]int, indirect func() (int, int)) {
    a, _ := Pair(x)
    x, b := Pair(y)
    a, b = Pair(x)
    c, _ := x, y
    y, d := x, y
    c, d = y, x
    e, ok := m[x]
    f, g, h := triple()
    i, j := bare()
    k, l := indirect()
    n, o := missing()
    if x > 0 { p, q := Pair(y); _, _ = p, q }
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        fn, pair = "go:api.go.use", "go:api.go.Pair"
        arg = f"value:{pair}:x"
        call = source.index(b"a, b = Pair")
        values = source.index(b"c, d = y")
        expected = [
            (arg, "go_flows", f"return:{pair}:0", 2),
            (f"return:{pair}:0", "go_returns", f"value:{fn}:a@{call}", 8),
            (f"return:{pair}:1", "go_returns", f"value:{fn}:b@{call}", 8),
            (f"value:{fn}:y", "go_flows", f"value:{fn}:c@{values}", 11),
            (f"value:{fn}:x", "go_flows", f"value:{fn}:d@{values}", 11),
            (fn, "go_calls", "go:api.go.triple", 13),
            (fn, "go_calls", "go:api.go.bare", 14),
            (f"return:{pair}:0", "go_returns", f"value:{fn}:p", 17),
            (f"return:{pair}:1", "go_returns", f"value:{fn}:q", 17),
        ]
        for line, name in ((6, "x"), (7, "y"), (8, "x"), (17, "y")):
            expected.extend([(fn, "go_calls", pair, line),
                             (f"value:{fn}:{name}", "go_flows", arg, line)])
        self.assertCountEqual(edges, expected)

    def index_parallel_example(self, source):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "api.go").write_text(source)
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            self.assertEqual(engine.index(db, root, go=True)["errors"], [])
            return db

    def test_parallel_local_reads(self):
        for second in ("a", "b"):
            with self.subTest(second=second):
                source = f"""package rates
func use(x, y, z int) (int, int) {{
    a, b := x, y
    {{ b := z; _ = b }}
    saved := a
    a, b = b,
        {second}
    return a, b
}}
"""
                db = self.index_parallel_example(source)
                fn = "go:api.go.use"
                c = f"value:{fn}:"
                ret = f"return:{fn}:"
                offset = source.index("a, b =")
                a, b = (c + f"{name}@{offset}" for name in "ab")
                inner = c + f"b@{source.index('b := z')}"
                expected = [
                    (c + "x", c + "a", 3), (c + "y", c + "b", 3),
                    (c + "z", inner, 4), (c + "a", c + "saved", 5),
                    (c + "b", a, 6), (c + second, b, 7),
                    (a, ret + "0", 8), (b, ret + "1", 8),
                ]
                self.assertCountEqual(db.execute(
                    "SELECT src, rel, dst, line FROM edges WHERE rel GLOB 'go_*'"),
                    [(src, "go_flows", dst, line) for src, dst, line in expected])
                for name in "xyz":
                    for dest, origin, length in ((ret + "0", "y", 3),
                                                 (ret + "1", "x" if second == "a" else "y", 3),
                                                 (c + "saved", "x", 2)):
                        self.check_paths(db, {}, c + name, dest, ["go_flows"] * length if name == origin else [])

    def test_nested_parallel_reads(self):
        for second in ("a", "b"):
            with self.subTest(second=second):
                source = f"""package rates
func use(x, y, z, w int) (int, int) {{
    a, b := x, y
    {{
        b := z
        saved := a
        {{
            a, b = b,
                {second}
        }}
        after := b
        _, _ = saved, after
    }}
    {{ b := w; sibling := b; _ = sibling }}
    return a, b
}}
"""
                db = self.index_parallel_example(source)
                c, ret = "value:go:api.go.use:", "return:go:api.go.use:"
                offset = source.index("a, b =")
                a, b = (c + f"{name}@{offset}" for name in "ab")
                inner = c + f"b@{source.index('b := z')}"
                sibling = c + f"b@{source.index('b := w')}"
                expected = [
                    (c + "x", c + "a", 3), (c + "y", c + "b", 3),
                    (c + "z", inner, 5), (c + "a", c + "saved", 6),
                    (inner, a, 8), (c + "a" if second == "a" else inner, b, 9),
                    (b, c + "after", 11),
                    (c + "w", sibling, 14), (sibling, c + "sibling", 14),
                    (a, ret + "0", 15), (c + "b", ret + "1", 15),
                ]
                self.assertCountEqual(db.execute(
                    "SELECT src, rel, dst, line FROM edges WHERE rel GLOB 'go_*'"),
                    [(src, "go_flows", dst, line) for src, dst, line in expected])
                for name in "xyzw":
                    for dest, origin, length in ((ret + "0", "z", 3), (ret + "1", "y", 2),
                                                 (c + "after", "x" if second == "a" else "z", 3),
                                                 (c + "saved", "x", 2), (c + "sibling", "w", 2)):
                        self.check_paths(db, {}, c + name, dest, ["go_flows"] * length if name == origin else [])

    def test_parallel_call_and_later_overwrite(self):
        for nested in (False, True):
            with self.subTest(nested=nested):
                self.check_parallel_call_and_later_overwrite(nested)

    def check_parallel_call_and_later_overwrite(self, nested):
        source = """package rates
func Pair(n int) (int, int) { return n, n }
func use(x, y, z int) (int, int) {
    var a, b = x, y
    a, b = (
        Pair(
            b))
    b = z
    return a, b
}
"""
        fn, pair = "go:api.go.use", "go:api.go.Pair"
        c, arg = f"value:{fn}:", f"value:{pair}:n"
        if nested:
            source = source.replace("a, b = (", "{ a, b = (").replace("b))", "b)) }")
        b = c + f"b@{source.index('a, b = (')}"
        db = self.index_parallel_example(source)
        self.assertCountEqual(db.execute(
            "SELECT src, rel, dst, line FROM edges WHERE rel GLOB 'go_*'"), [
            (arg, "go_flows", f"return:{pair}:0", 2),
            (arg, "go_flows", f"return:{pair}:1", 2),
            (c + "y", "go_flows", c + "b", 4),
            (fn, "go_calls", pair, 6),
            (c + "b", "go_flows", arg, 7),
            (f"return:{pair}:0", "go_returns", c + "a", 6),
            (c + "z", "go_flows", b, 8),
            (c + "a", "go_flows", f"return:{fn}:0", 9),
            (b, "go_flows", f"return:{fn}:1", 9),
        ])

        for name in "xyz":
            self.check_paths(db, {}, c + name, f"return:{fn}:0",
                             ["go_flows"] * 3 + ["go_returns", "go_flows"] if name == "y" else [])
            self.check_paths(db, {}, c + name, f"return:{fn}:1", ["go_flows"] * 2 if name == "z" else [])

    def test_branch_parallel_reads(self):
        for second in ("a", "b"):
            with self.subTest(second=second):
                source = f"""package rates
func use(x, y, z int) (int, int) {{
    a, b := x, y
    if a > 0 {{
        a, b = b,
            {second}
    }} else {{
        a, b = z, z
    }}
    return a, b
}}
"""
                offset = source.index("if a")
                a, b = (f"{name}@{offset}" for name in "ab")
                self.check_branch_edges(source, [
                    ("x", "a", 3), ("y", "b", 3),
                    ("b", a, 5), (second, b, 6),
                    ("z", a, 8), ("z", b, 8),
                    (a, "return:0", 10), (b, "return:1", 10),
                ])

    def test_branch_parallel_intermediate_writes(self):
        source = """package rates
func use(x, y, z int) (int, int) {
    a, b := x, y
    if z > 0 {
        a, b = y, x
        a, b = b, a
        saved := a
        _ = saved
    } else {
        a, b = x, z
    }
    a = z
    return a, b
}
"""
        first = source.index("a, b = y")
        left, right = f"a@{first}", f"b@{first + 3}"
        saved = f"a@{source.index('a, b = b')}"
        self.check_branch_edges(source, [
            ("y", left, 5), ("x", right, 5),
            (right, saved, 6), (left, "b", 6), (saved, "saved", 7),
            ("z", "b", 10), ("z", "a", 12),
            ("a", "return:0", 13), ("b", "return:1", 13),
        ])

    def test_branch_parallel_call(self):
        source = """package rates
func pair(input int) (int, int) { return input, 0 }
func use(x, y, z int) (int, int) {
    a, b := x, y
    if a > 0 {
        a, b = (
            pair(b))
        saved := a
        _ = saved
    } else {
        a, b = y, z
    }
    a = z
    return a, b
}
"""
        fn, pair = "go:api.go.use", "go:api.go.pair"
        c = f"value:{fn}:"
        arg = f"value:{pair}:input"
        inside = c + f"a@{source.index('a, b = (')}"
        joined = c + f"b@{source.index('if a')}"
        replaced = c + f"a@{source.index('if a')}"
        self.assertCountEqual(go_analysis.compile_files({"api.go": source.encode()})["api.go"], [
            (arg, "go_flows", f"return:{pair}:0", 2),
            (c + "x", "go_flows", c + "a", 4), (c + "y", "go_flows", c + "b", 4),
            (fn, "go_calls", pair, 7), (c + "b", "go_flows", arg, 7),
            (f"return:{pair}:0", "go_returns", inside, 7),
            (f"return:{pair}:1", "go_returns", joined, 7),
            (inside, "go_flows", c + "saved", 8), (c + "z", "go_flows", joined, 11),
            (c + "z", "go_flows", replaced, 13),
            (replaced, "go_flows", f"return:{fn}:0", 14),
            (joined, "go_flows", f"return:{fn}:1", 14),
        ])

    def test_branch_parallel_initializer_local(self):
        for both in (True, False):
            with self.subTest(both=both):
                source = f"""package rates
func use(x, y, z int, cond bool) (int, int) {{
    a, b := x, x
    if t := x; cond {{
        t, a = y, z
        b = t
    }} else {{
        {"t, a = z, y" if both else "a = y"}
        b = t
    }}
    return a, b
}}
"""
                left = f"t@{source.index('t, a = y')}"
                right = f"t@{source.index('t, a = z')}" if both else "t"
                self.check_branch_edges(source, [
                    ("x", "t", 4),
                    ("y", left, 5), ("z", "a", 5), (left, "b", 6),
                    *([("z", right, 8)] if both else []),
                    ("y", "a", 8), (right, "b", 9),
                    ("a", "return:0", 11), ("b", "return:1", 11),
                ])

    def test_branch_parallel_shadow(self):
        source = """package rates
func use(x, y, z int) (int, int) {
    a, b := x, y
    if z > 0 {
        a := z
        a, b = y, a
        _ = a
    } else {
        a, b = z, x
    }
    return a, b
}
"""
        shadow = f"a@{source.index('a := z')}"
        self.check_branch_edges(source, [
            ("x", "a", 3), ("z", shadow, 5), ("y", f"a@{source.index('a, b = y')}", 6),
            (shadow, "b", 6), ("z", "a", 9), ("x", "b", 9),
            ("a", "return:0", 11), ("b", "return:1", 11),
        ])

    def check_branch_edges(self, source, expected):
        fn = "go:api.go.use"

        def node(name):
            if name.startswith("return:"):
                return f"return:{fn}:{name[-1]}"
            return f"value:{fn}:{name}"

        self.assertCountEqual(go_analysis.compile_files({"api.go": source.encode()})["api.go"],
                              [(node(src), "go_flows", node(dst), line) for src, dst, line in expected])

    def test_parallel_assignment_exclusions(self):
        cases = [
            "a, a = y, x", "a, _ = y, x", "a, global = y, x", "a, x = y, x",
            "a, m[x] = y, x", "a, b, x = y, x, y", "a, b = indirect(x)",
            "if x > 0 { a, b = y, x }", "a, b = y, x; _ = func() int { return b }",
            "goto end; a, b = y, x; end:",
        ]
        cases.extend(["for x > 0 { { a, b = y, x } }", "switch x { default: { a, b = y, x } }",
                      "select { default: { a, b = y, x } }", "_ = func() { a, b = y, x }"])
        branch = "if x > 0 { a, b = y, x } else { a, b = x, y }"
        cases.extend([branch + "; _ = func() int { return b }", "goto end; " + branch + "; end:",
                      "if x > 0 { " + branch + " } else { a, b = x, y }",
                      branch.replace("a, b = x, y", "a, b = indirect(x)"),
                      branch.replace("a, b = x, y", "a, b = x, y; for x > 0 { break }")])
        cases.extend(branch.replace("a, b = x, y", lhs + " = x, y")
                     for lhs in ("a, a", "a, _", "a, global", "a, x", "a, m[x]"))
        cases += ["{ " + statement + " }" for statement in cases]
        source = "package rates\nvar global int\n"
        for i, statement in enumerate(cases):
            source += f"""func use{i}(x, y int, m map[int]int, indirect func(int) (int, int)) int {{
    a, b := x, y
    {statement}
    return a + b
}}
"""
        expected = []
        for i in range(len(cases)):
            fn = f"go:api.go.use{i}"
            c = f"value:{fn}:"
            for src, dst in (("x", "a"), ("y", "b")):
                expected.append((c + src, "go_flows", c + dst, 4 + 5 * i))
                expected.append((c + dst, "go_flows", "return:" + fn, 6 + 5 * i))
        self.assertCountEqual(go_analysis.compile_files({"api.go": source.encode()})["api.go"], expected)

    def test_nested_pair_bindings(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func Wrap(x int) (int, int) { return Pair(x) }
func use(a, b int) int {
    {
        a, other := a,
            b
        {
            a, other := (
                Pair(other))
            _, _ = a, other
            inner := a + other
            _ = inner
        }
        outer := a + other
        _ = outer
    }
    {
        a, other := (
            Wrap(b))
        return a + other
    }
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        fn, pair, wrap = ("go:api.go." + name for name in ("use", "Pair", "Wrap"))
        c = f"value:{fn}:"
        first = source.index(b"a, other :=")
        inner = source.index(b"a, other :=", first + 1)
        sibling = source.index(b"a, other :=", inner + 1)
        outer_a = c + f"a@{first}"
        arg, param = f"value:{pair}:x", f"value:{wrap}:x"
        expected = [
            (arg, "go_flows", f"return:{pair}:0", 2),
            (wrap, "go_calls", pair, 3),
            (param, "go_flows", arg, 3),
            (c + "a", "go_flows", outer_a, 6),
            (c + "b", "go_flows", c + "other", 7),
            (fn, "go_calls", pair, 10),
            (c + "other", "go_flows", arg, 10),
            (outer_a, "go_flows", c + "outer", 15),
            (c + "other", "go_flows", c + "outer", 15),
            (fn, "go_calls", wrap, 20),
            (c + "b", "go_flows", param, 20),
        ]
        for i, name in enumerate(("a", "other")):
            offset = len(b"a, ") if i else 0
            nested = c + f"{name}@{inner + offset}"
            adjacent = c + f"{name}@{sibling + offset}"
            expected.extend([
                (f"return:{pair}:{i}", "go_returns", f"return:{wrap}:{i}", 3),
                (f"return:{pair}:{i}", "go_returns", nested, 10),
                (nested, "go_flows", c + "inner", 12),
                (f"return:{wrap}:{i}", "go_returns", adjacent, 20),
                (adjacent, "go_flows", "return:" + fn, 21),
            ])
        self.assertCountEqual(edges, expected)

    def test_nested_pair_exclusions(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func use(x int, m map[int]int, indirect func(int) (int, int)) {
    {
        a, _ := Pair(x)
        a, b := Pair(x)
        a, b = Pair(x)
        c, ok := m[x]
        d, e := indirect(x)
        f, g := missing(x)
        h, i, j := x, x, x
        if k, l := Pair(x); k == l {} else {}
        if n, o := x, x; n == o {} else {}
        _ = func() { p, q := Pair(x); _, _ = p, q }
    }
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        fn, pair = "go:api.go.use", "go:api.go.Pair"
        arg = f"value:{pair}:x"
        expected = [(arg, "go_flows", f"return:{pair}:0", 2)]
        offset = source.index(b"a, b = Pair")
        expected.extend((f"return:{pair}:{i}", "go_returns", f"value:{fn}:{name}@{offset}", 7)
                        for i, name in enumerate("ab"))
        for line in (5, 6, 7, 12):
            expected.extend([(fn, "go_calls", pair, line),
                             (f"value:{fn}:x", "go_flows", arg, line)])
        self.assertCountEqual(edges, expected)

    def test_switch_pair_bindings(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func use(a, b int) int {
    switch a {
    case 1:
        a, other := a,
            b
        {
            left, right := a, other
            _ = left + right
        }
        a = b
        return a + other
    default:
        a, other := (
            Pair(b))
        result := a + other
        _ = result
    }
    return a
}
"""
        fn, pair = "go:api.go.use", "go:api.go.Pair"
        c, arg = f"value:{fn}:", f"value:{pair}:x"
        first = c + "a@" + str(source.index(b"a, other :="))
        second = c + "a@" + str(source.rindex(b"a, other :="))
        other = c + "other@" + str(source.rindex(b"other :="))
        self.assertCountEqual(go_analysis.compile_files({"api.go": source})["api.go"], [
            (arg, "go_flows", f"return:{pair}:0", 2),
            (c + "a", "go_flows", first, 6),
            (c + "b", "go_flows", c + "other", 7),
            (first, "go_flows", c + "left", 9),
            (c + "other", "go_flows", c + "right", 9),
            (c + "b", "go_flows", first, 12),
            (first, "go_flows", "return:" + fn, 13),
            (c + "other", "go_flows", "return:" + fn, 13),
            (fn, "go_calls", pair, 16),
            (c + "b", "go_flows", arg, 16),
            (f"return:{pair}:0", "go_returns", second, 16),
            (f"return:{pair}:1", "go_returns", other, 16),
            (second, "go_flows", c + "result", 17),
            (other, "go_flows", c + "result", 17),
            (c + "a", "go_flows", "return:" + fn, 20),
        ])

    def test_type_switch_pair_bindings(self):
        source = b"""package rates
func use(v, x any) any {
    switch x := v.(type) {
    case int:
        a, b := x, v
        return []any{a, b}
    default:
        a, b := v, x
        _ = a
        _ = b
    }
    return x
}
"""
        c, result = "value:go:api.go.use:", "return:go:api.go.use"
        integer = c + "x@" + str(source.index(b"case int"))
        fallback = c + "x@" + str(source.index(b"default"))
        self.assertCountEqual(go_analysis.compile_files({"api.go": source})["api.go"], [
            (c + "v", "go_flows", integer, 3),
            (c + "v", "go_flows", fallback, 3),
            (integer, "go_flows", c + "a", 5),
            (c + "v", "go_flows", c + "b", 5),
            (c + "a", "go_flows", result, 6),
            (c + "b", "go_flows", result, 6),
            (c + "v", "go_flows", c + "a@" + str(source.index(b"a, b := v")), 8),
            (fallback, "go_flows", c + "b@" + str(source.index(b"b := v")), 8),
            (c + "x", "go_flows", result, 12),
        ])

    def test_select_pair_bindings(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func use(a, b int, ch chan int) int {
    select {
    case v, ok := <-ch:
        a, other := a,
            v
        a = b
        if ok { return a + other }
    case ch <- PairValue(b):
        a, other := (
            Pair(b))
        {
            left, right := other, a
            return left + right
        }
    default:
        a, other := b, a
        return a + other
    }
    return a
}
func PairValue(x int) int { return x }
"""
        fn, pair, send = "go:api.go.use", "go:api.go.Pair", "go:api.go.PairValue"
        c = f"value:{fn}:"
        result = "return:" + fn
        receive = c + "a@" + str(source.index(b"a, other := a"))
        sent = c + "a@" + str(source.index(b"a, other := ("))
        spare = c + "other@" + str(source.index(b"other := ("))
        fallback = c + "a@" + str(source.index(b"a, other := b"))
        last = c + "other@" + str(source.index(b"other := b"))
        self.assertCountEqual(go_analysis.compile_files({"api.go": source})["api.go"], [
            (f"value:{pair}:x", "go_flows", f"return:{pair}:0", 2),
            (c + "a", "go_flows", receive, 6),
            (c + "v", "go_flows", c + "other", 7),
            (c + "b", "go_flows", receive, 8),
            (receive, "go_flows", result, 9),
            (c + "other", "go_flows", result, 9),
            (fn, "go_calls", send, 10),
            (c + "b", "go_flows", f"value:{send}:x", 10),
            (fn, "go_calls", pair, 12),
            (c + "b", "go_flows", f"value:{pair}:x", 12),
            (f"return:{pair}:0", "go_returns", sent, 12),
            (f"return:{pair}:1", "go_returns", spare, 12),
            (spare, "go_flows", c + "left", 14),
            (sent, "go_flows", c + "right", 14),
            (c + "left", "go_flows", result, 15),
            (c + "right", "go_flows", result, 15),
            (c + "b", "go_flows", fallback, 18),
            (c + "a", "go_flows", last, 18),
            (fallback, "go_flows", result, 19),
            (last, "go_flows", result, 19),
            (c + "a", "go_flows", result, 21),
            (f"value:{send}:x", "go_flows", "return:" + send, 23),
        ])

    def test_switch_pair_exclusions(self):
        source = b"""package rates
func Pair(x int) (int, int) { return x, 0 }
func use(x int, m map[int]int, ch chan int, indirect func(int) (int, int)) {
    switch x {
    default:
        a, _ := Pair(x)
        a, b := Pair(x)
        a, b = Pair(x)
        c, ok := m[x]
        d, e := indirect(x)
        f, g := missing(x)
        h, i, j := x, x, x
        if k, l := Pair(x); k == l {} else {}
        if n, o := x, x; n == o {} else {}
        _ = func() { p, q := Pair(x); _, _ = p, q }
    }
    select {
    case <-ch:
        r, s := Pair(x)
    default:
        t, u := x, x
        t, u = Pair(x)
        t, w := Pair(x)
        z, _ := Pair(x)
        v, ok := <-ch
        j, k := indirect(x)
        l, n, o := x, x, x
        if p, q := Pair(x); p == q {} else {}
        _ = func() { r, s := Pair(x); _, _ = r, s }
    }
}
"""
        fn, pair = "go:api.go.use", "go:api.go.Pair"
        arg = f"value:{pair}:x"
        expected = [(arg, "go_flows", f"return:{pair}:0", 2)]
        c = f"value:{fn}:"
        expected.extend([
            (f"return:{pair}:0", "go_returns", c + "r", 19),
            (f"return:{pair}:1", "go_returns", c + "s", 19),
            (c + "x", "go_flows", c + "t", 21),
            (c + "x", "go_flows", c + "u", 21),
        ])
        for line in (6, 7, 8, 13, 19, 22, 23, 24, 28):
            expected.extend([(fn, "go_calls", pair, line),
                             (f"value:{fn}:x", "go_flows", arg, line)])
        self.assertCountEqual(go_analysis.compile_files({"api.go": source})["api.go"], expected)

    def test_pair_return_swap(self):
        self.check_pair_return_swap(imported=False)

    def test_imported_pair_return_swap(self):
        self.check_pair_return_swap(imported=True)

    def test_forwarded_pair_return_swap(self):
        self.check_pair_return_swap(imported=False, forwarded=True)

    def test_imported_forwarded_pair_return_swap(self):
        self.check_pair_return_swap(imported=True, forwarded=True)

    def test_body_pair_return_swap(self):
        for imported in (False, True):
            for forwarded in (False, True):
                with self.subTest(imported=imported, forwarded=forwarded):
                    self.check_pair_return_swap(imported=imported, forwarded=forwarded, ordinary=True)

    def test_nested_pair_return_swap(self):
        for imported in (False, True):
            for forwarded in (False, True):
                with self.subTest(imported=imported, forwarded=forwarded):
                    self.check_pair_return_swap(imported=imported, forwarded=forwarded, nested=True)

    def test_switch_pair_return_swap(self):
        for clause in ("switch { case true:", "switch interface{}(items).(type) { default:"):
            for imported in (False, True):
                for forwarded in (False, True):
                    with self.subTest(clause=clause, imported=imported, forwarded=forwarded):
                        self.check_pair_return_swap(imported=imported, forwarded=forwarded, clause=clause)

    def test_select_pair_return_swap(self):
        for clause in ("select { case <-ch:", "select { default:"):
            for imported in (False, True):
                for forwarded in (False, True):
                    with self.subTest(clause=clause, imported=imported, forwarded=forwarded):
                        self.check_pair_return_swap(imported=imported, forwarded=forwarded, clause=clause)

    def test_local_var_pair_bindings(self):
        for opening in ("{", "switch x { case 1:", "switch any(x).(type) { default:",
                        "select { case <-ch:", "select { default:"):
            with self.subTest(opening=opening):
                source = b"""package rates
func Pair(n int) (int, int) { return n, 0 }
func use(x, y int, ch chan int) int {
    var left, right = x, y
    OPEN
        var (
            x, y int = y,
                x
            unused, _ = Pair(left)
            left, right = (
                Pair(x))
        )
        inner := left + right + y + unused
        _ = inner
    }
    left = y
    return left + right
}
""".replace(b"OPEN", opening.encode())
                edges = go_analysis.compile_files({"api.go": source})["api.go"]
                fn, pair = "go:api.go.use", "go:api.go.Pair"
                c, arg = f"value:{fn}:", f"value:{pair}:n"
                x = c + f"x@{source.index(b'x, y int =')}"
                y = c + f"y@{source.index(b'y int =')}"
                left = c + f"left@{source.index(b'left, right = (')}"
                right = c + f"right@{source.index(b'right = (')}"
                replacement = c + f"left@{source.index(b'left = y')}"
                self.assertCountEqual(edges, [
                    (arg, "go_flows", f"return:{pair}:0", 2),
                    (c + "x", "go_flows", c + "left", 4),
                    (c + "y", "go_flows", c + "right", 4),
                    (c + "y", "go_flows", x, 7),
                    (c + "x", "go_flows", y, 8),
                    (fn, "go_calls", pair, 9),
                    (c + "left", "go_flows", arg, 9),
                    (fn, "go_calls", pair, 11),
                    (x, "go_flows", arg, 11),
                    (f"return:{pair}:0", "go_returns", left, 11),
                    (f"return:{pair}:1", "go_returns", right, 11),
                    *((src, "go_flows", c + "inner", 13) for src in (left, right, y, c + "unused")),
                    (c + "y", "go_flows", replacement, 16),
                    (replacement, "go_flows", "return:" + fn, 17),
                    (c + "right", "go_flows", "return:" + fn, 17),
                ])

    def test_local_var_pair_exclusions(self):
        source = b"""package rates
func Pair(n int) (int, int) { return n, 0 }
func Bare(n int) (a, b int) { return }
func Triple(n int) (int, int, int) { return n, n, n }
var global, other = Pair(1)
func use(x int, m map[int]int, ch chan int, v any, f func(int) (int, int)) {
    var (
        a, b int
        _, c = x, x
        d, _ = Pair(x)
        e, ok = m[x]
        g, received = <-ch
        h, valid = v.(int)
        i, j = f(x)
        k, l = Bare(x)
        p, q = Triple(x)
        r, s, t = x, x, x
        u, w = Missing(x)
    )
    _ = func() { var inner, spare = Pair(x) }
}
"""
        edges = go_analysis.compile_files({"api.go": source})["api.go"]
        fn = "go:api.go.use"
        expected = [("value:go:api.go.Pair:n", "go_flows", "return:go:api.go.Pair:0", 2)]
        for name, line in (("Pair", 10), ("Bare", 15), ("Triple", 16)):
            target = "go:api.go." + name
            expected.extend([(fn, "go_calls", target, line),
                             (f"value:{fn}:x", "go_flows", f"value:{target}:n", line)])
        self.assertCountEqual(edges, expected)

    def test_local_var_pair_return_swap(self):
        for imported in (False, True):
            for forwarded in (False, True):
                with self.subTest(imported=imported, forwarded=forwarded):
                    self.check_pair_return_swap(imported=imported, forwarded=forwarded, local_var=True)

    def test_reassigned_pair_return_swap(self):
        for imported in (False, True):
            for forwarded in (False, True):
                with self.subTest(imported=imported, forwarded=forwarded):
                    self.check_pair_return_swap(imported=imported, forwarded=forwarded, reassigned=True)

    def test_nested_reassigned_pair_return_swap(self):
        for imported in (False, True):
            for forwarded in (False, True):
                with self.subTest(imported=imported, forwarded=forwarded):
                    self.check_pair_return_swap(imported=imported, forwarded=forwarded,
                                                nested=True, reassigned=True)

    def test_branch_pair_return_swap(self):
        for imported in (False, True):
            for forwarded in (False, True):
                with self.subTest(imported=imported, forwarded=forwarded):
                    self.check_pair_return_swap(imported=imported, forwarded=forwarded, branch=True)

    def check_pair_return_swap(self, *, imported, forwarded=False, ordinary=False, nested=False,
                               clause=None, local_var=False, reassigned=False, branch=False):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repos"
            shop = root / "shop"
            shop.mkdir(parents=True)
            (root / "sibling").mkdir()
            api = "shop/api.go"
            helper = "shop/pricing/pair.go" if imported else "shop/pair.go"
            batch = {api, helper}
            header, prefix = "package rates", ""
            if imported:
                (shop / "pricing").mkdir()
                (shop / "go.mod").write_text("module example.local/shop\n")
                batch.add("shop/go.mod")
                header += '\nimport "example.local/shop/pricing"'
                prefix = "pricing."
            callee = "Wrap" if forwarded else prefix + "Pair"
            if branch:
                call_line, range_line = 6, 12
                selection = f"""    chosen, spare := items, items
    if items != nil {{
        chosen, spare = (
            {callee}(items))
    }} else {{
        chosen, spare = nil, nil
    }}
    selected := chosen
    _ = spare"""
            elif nested and reassigned:
                call_line, range_line = 6, 10
                selection = f"""    chosen, spare := items, items
    {{
        chosen, spare = (
            {callee}(items))
    }}
    selected := chosen
    _ = spare"""
            elif reassigned:
                call_line, range_line = 5, 8
                selection = f"""    chosen, spare := items, items
    chosen, spare = (
        {callee}(items))
    selected := chosen
    _ = spare"""
            elif local_var:
                call_line, range_line = 4, 7
                selection = f"""    var chosen, spare map[int]int = (
        {callee}(items))
    selected := chosen
    _ = spare"""
            elif nested or clause:
                call_line, range_line = 6, 10
                opening = clause or "{"
                selection = f"""    var selected map[int]int
    {opening}
        chosen, spare := (
            {callee}(items))
        selected = chosen
        _ = spare
    }}"""
            elif ordinary:
                call_line, range_line = 3, 6
                selection = f"""    chosen, spare := {callee}(items)
    selected := chosen
    _ = spare"""
            else:
                call_line, range_line = 4, 9
                selection = f"""    selected := items
    if chosen, spare := {callee}(items); spare == nil {{
        selected = chosen
    }} else {{
        selected = nil
    }}"""
            channel = ", ch chan int" if clause and clause.startswith("select") else ""
            caller = header + f"""
func Use(items map[int]int{channel}) int {{
{selection}
    for _, local := range selected {{
        return local
    }}
    Missing()
    return 0
}}
"""
            if forwarded:
                caller += f"""func Wrap(input map[int]int) (map[int]int, map[int]int) {{
    return {prefix}Pair(input)
}}
"""
            (root / api).write_text(caller)
            sibling_api = "sibling/api.go"
            (root / sibling_api).write_text(
                "package rates\nfunc Use() { Pair() }\nfunc Other() { Missing() }\n"
            )
            database = Path(tmp) / "index.db"
            db = sqlite3.connect(database)
            self.addCleanup(db.close)
            fn, pair = "go:" + api + ".Use", "go:" + helper + ".Pair"
            c = "value:" + fn + ":"
            arg = "value:" + pair + ":input"
            returns = [f"return:{pair}:{i}" for i in range(2)]
            bindings = [c + "chosen", c + "spare"]
            line = call_line + int(imported)
            loop_line = range_line + int(imported)
            previous = None
            for step, pos in enumerate((0, 1, 0)):
                package = "pricing" if imported else "rates"
                expressions = ("input, nil", "nil, input")[pos]
                (root / helper).write_text(f"""package {package}
func Pair(input map[int]int) (map[int]int, map[int]int) {{
    return {expressions}
}}
""")
                with patch.object(go_analysis, "compile_files", wraps=go_analysis.compile_files) as compile_go:
                    result = engine.index(db, root, go=True)
                self.assertEqual(result["errors"], [])
                batches = [batch] if step else [batch, {sibling_api}]
                self.assertCountEqual([set(call.args[0]) for call in compile_go.call_args_list], batches)
                self.assertEqual(result["reindexed"], sum(map(len, batches)))
                if not step:
                    view = self.scoped(database, "shop")
                    sibling = self.scoped(database, "sibling")
                    baseline = self.snapshot(sibling)
                self.assertEqual(self.snapshot(sibling), baseline)
                digests = {path: hashlib.sha256((root / path).read_bytes()).hexdigest()
                           for path in (api, helper, sibling_api)}
                sibling_ref = dict(path=sibling_api, digest=digests[sibling_api])
                self.assertEqual(graph.run(sibling, "index_status")["go_unresolved_calls"], dict(
                    count=2, truncated=False, samples=[
                        dict(sibling_ref, line=2, column=14, name="Pair", reason="no_declaration"),
                        dict(sibling_ref, line=3, column=16, name="Missing", reason="no_declaration"),
                    ]))
                self.assertEqual(graph.run(sibling, "get_evidence", **sibling_ref, line=2)["untrusted_excerpt"],
                                 "func Use() { Pair() }")
                if step:
                    with self.assertRaises(ValueError):
                        graph.run(view, "get_evidence", path=helper, line=3, digest=previous)
                previous = digests[helper]
                for other, path in ((view, sibling_api), (sibling, api), (sibling, helper)):
                    with self.assertRaises(ValueError):
                        graph.run(other, "get_evidence", path=path, line=3, digest=digests[path])
                self.assertEqual(graph.run(view, "index_status")["go_unresolved_calls"], dict(
                    count=1, truncated=False, samples=[dict(path=api, line=loop_line + 3, column=5,
                        digest=digests[api], name="Missing", reason="no_declaration")]))
                target = "go:" + api + ".Wrap" if forwarded else pair
                param = "value:" + target + ":input"
                calls = [(fn, "go_calls", target, api, line)]
                chain = [(c + "items", "go_flows", param, api, line)]
                boundaries = [[], []]
                if forwarded:
                    forward_line = loop_line + 7
                    calls.append((target, "go_calls", pair, api, forward_line))
                    chain.append((param, "go_flows", arg, api, forward_line))
                for i in range(2):
                    result = f"return:{target}:{i}"
                    if forwarded:
                        boundaries[i].append((returns[i], "go_returns", result, api, forward_line))
                    boundaries[i].append((result, "go_returns", bindings[i], api, line))
                chain.append((arg, "go_flows", returns[pos], helper, 3))
                chain.extend(boundaries[pos])
                selected = c + "selected"
                if nested and not reassigned:
                    selected += f"@{caller.index('selected = chosen')}"
                selection_line = line + (4 if branch else 2 if nested and reassigned else 1)
                tail = [
                    (bindings[0], "go_flows", selected, api, selection_line),
                    (selected, "go_flows", c + "local", api, loop_line),
                ]
                expected = calls + chain + boundaries[1 - pos] + tail + [
                    (c + "local", "go_flows", "return:" + fn, api, loop_line + 1),
                ]
                self.assertCountEqual(view.execute(
                    "SELECT src, rel, dst, path, line FROM edges WHERE rel GLOB 'go_*'"), expected)
                for path, number in {(e[3], e[4]) for e in expected} | {(api, loop_line + 3)}:
                    excerpt = graph.run(view, "get_evidence", path=path, line=number, digest=digests[path])
                    self.assertEqual(excerpt["untrusted_excerpt"], (root / path).read_text().splitlines()[number - 1])
                for i in range(2):
                    self.check_paths(view, {}, returns[i], bindings[1 - i], [])
                self.check_paths(view, {}, c + "items", bindings[1 - pos], [])
                self.check_paths(view, {}, returns[1], c + "local", [])
                for origin, dest, hops in (
                    (returns[0], bindings[0], boundaries[0]),
                    (returns[1], bindings[1], boundaries[1]),
                    (returns[0], c + "local", boundaries[0] + tail),
                    (c + "items", bindings[pos], chain),
                    (c + "items", c + "local", chain + tail if pos == 0 else []),
                ):
                    for direction in ("forward", "backward"):
                        start, end = origin, dest
                        if direction == "backward":
                            start, end = end, start
                            hops = hops[::-1]
                        path = graph.run(view, "find_path", node=start, end=end, direction=direction)
                        self.assertEqual(path["path_found"], bool(hops))
                        self.assertEqual([
                            (e["source"], e["relation"], e["target"], e["path"], e["line"], e["digest"])
                            for e in path["evidence"]
                        ], [(*e, digests[e[3]]) for e in hops])
                self.check_rebuild(db, root)

    def test_conservative_local_branches(self):
        cases = {
            "oneArm": "if ok, n := flag, input; ok { x = n } else { x := 3; _ = x }",
            "blank": "if ok, _ := flag, input; ok { x = 1 } else { x = 3 }",
            "three": "if ok, n, m := triple(); ok { x = n } else { x = m }",
            "blankPair": "if ok, _ := pair(flag, input); ok { x = 1 } else { x = 3 }",
            "indirect": "f := pair; if ok, n := f(flag, input); ok { x = n } else { x = 3 }",
            "unknown": "if ok, n := missing(); ok { x = n } else { x = 3 }",
            "bodyless": "if ok, n := external(); ok { x = n } else { x = 3 }",
            "forward": "if ok, n := forwarded(); ok { x = n } else { x = 3 }",
            "bare": "if ok, n := named(); ok { x = n } else { x = 3 }",
            "lookup": "if n, ok := map[int]int{}[input]; ok { x = n } else { x = 3 }",
            "assign": "if flag = !flag; flag { x = 1 } else { x = 2 }",
            "increment": "if input++; flag { x = 1 } else { x = 2 }",
            "incomplete": "if ok := flag; ok { x = 1 } else { _ = input }",
            "self": "if ok := flag; ok { x = x + 1 } else { x = 2 }",
            "captured": "_ = func() int { return x }; if ok := flag; ok { x = 1 } else { x = 2 }",
            "skip": "if flag { goto done }; if ok := flag; ok { x = 1 } else { x = 2 }; done:",
            "loop": "if flag { x = 1; for flag { break } } else { x = 2; x = 3 }",
            "dependent": "if flag { x = 1; x = x + 1 } else { x = 2; x = 3 }",
            "local": "if flag { x := input; x = 2; _ = x } else { x = 3; x = 4 }",
            "partial": "if flag { x = 1 }",
            "first": "if flag { x = x + 1 } else { x = 2 }",
            "second": "if flag { x = 1 } else { x = x + 2 }",
            "shadow": "if flag { x := 1; _ = x } else { x = 2 }",
            "nested": "if flag { if input > 0 { x = 1 } } else { x = 2 }",
            "chain": "if flag { x = 1 } else if input > 0 { x = 2 }",
            "compound": "if flag { x += 1 } else { x = 2 }",
            "jump": "if flag { goto done }; if flag { x = 1 } else { x = 2 }; done:",
        }
        source = "package rates\n" + "".join(
            f"func {name}(input int, flag bool) int {{\n    x := input\n    {branch}\n    return x\n}}\n"
            for name, branch in cases.items()
        )
        source += """func pair(flag bool, input int) (bool, int) { return flag, input }
func triple() (bool, int, int) { return true, 1, 2 }
func external() (bool, int)
func forwarded() (bool, int) { return external() }
func named() (ok bool, n int) { return }
"""
        edges = go_analysis.compile_files({"api.go": source.encode()})["api.go"]
        self.assertFalse(any(src == "return:go:api.go.pair" for src, _, _, _ in edges))
        self.assertFalse(any(rel == "go_returns" and dst.startswith("value:")
                             for _, rel, dst, _ in edges))
        for index, name in enumerate(cases):
            with self.subTest(name=name):
                scope = f"go:api.go.{name}"
                prefix = f"value:{scope}:"
                line = 3 + 5 * index
                self.assertIn((prefix + "input", "go_flows", prefix + "x", line), edges)
                self.assertIn((prefix + "x", "go_flows", "return:" + scope, line + 2), edges)

    def test_local_names_after_block_exit(self):
        edges = go_analysis.compile_files({"api.go": b"""package rates
func consume(value int) {}
func save(value int) {}
func separate(input, other, replacement int) int {
    { x := input; consume(x) }
    { x := other; save(x) }
    x := replacement
    return x
}
func jump(input, replacement int) int {
    { x := input; consume(x) }
    x := replacement
    goto done
done:
    return x
}
"""})["api.go"]
        for name, first, assignment, last in (("separate", 5, 7, 8), ("jump", 11, 12, 15)):
            with self.subTest(name=name):
                scope = f"go:api.go.{name}"
                prefix = f"value:{scope}:"
                flows = [edge for edge in edges if edge[0].startswith(prefix)]
                routes = [
                    ("input", first, "value:go:api.go.consume:value", first),
                    ("replacement", assignment, "return:" + scope, last),
                ]
                if name == "separate":
                    routes.append(("other", 6, "value:go:api.go.save:value", 6))
                expected = []
                locals_seen = set()
                for source, write, destination, read in routes:
                    local, = [dst for src, _, dst, _ in flows if src == prefix + source]
                    self.assertNotIn(local, locals_seen)
                    locals_seen.add(local)
                    expected.extend([
                        (prefix + source, "go_flows", local, write),
                        (local, "go_flows", destination, read),
                    ])
                self.assertCountEqual(flows, expected)

    def test_type_switch_case_locals(self):
        edges = go_analysis.compile_files({"api.go": b"""package rates
func consume(value any) {}
func choose(x int, v any) int {
    switch x := v.(type) {
    case int:
        return x
    default:
        consume(x)
    }
    consume(x)
    return 0
}
"""})["api.go"]
        prefix = "value:go:api.go.choose:"
        sink = "value:go:api.go.consume:value"
        result = "return:go:api.go.choose"
        flows = [edge for edge in edges if edge[1] == "go_flows"]
        integer, = [src for src, _, dst, _ in flows if dst == result]
        fallback, = [src for src, _, dst, line in flows if dst == sink and line == 8]
        self.assertEqual(len({integer, fallback, prefix + "x"}), 3)
        self.assertCountEqual(flows, [
            (prefix + "v", "go_flows", integer, 4),
            (prefix + "v", "go_flows", fallback, 4),
            (integer, "go_flows", result, 6),
            (fallback, "go_flows", sink, 8),
            (prefix + "x", "go_flows", sink, 10),
        ])

    def test_local_reaching_writes(self):
        edges = go_analysis.compile_files({"api.go": b"""package rates
func earlier(input, replacement int) int {
    copied := input
    saved := copied
    copied = replacement
    _ = saved
    return copied
}
func conditional(input int, flag bool) int {
    copied := input
    if flag { copied = 0 }
    return copied
}
func self(input int) int {
    copied := input
    copied = copied + 1
    return copied
}
func shadow(input, other int) int {
    copied := input
    {
        copied := other
        _ = copied
        copied = 0
    }
    return copied
}
"""})["api.go"]
        for name, first, last in (("conditional", 10, 12), ("self", 15, 17), ("shadow", 20, 26)):
            with self.subTest(name=name):
                scope = f"go:api.go.{name}"
                prefix = f"value:{scope}:"
                flows = [edge for edge in edges if edge[0].startswith(prefix)]
                self.assertIn((prefix + "input", "go_flows", prefix + "copied", first), flows)
                self.assertIn((prefix + "copied", "go_flows", "return:" + scope, last), flows)
                if name == "shadow":
                    inner, = [dst for src, _, dst, _ in flows if src == prefix + "other"]
                    self.assertNotEqual(inner, prefix + "copied")

        prefix = "value:go:api.go.earlier:"
        flows = [edge for edge in edges if edge[0].startswith(prefix)]
        replacement, = [dst for src, _, dst, _ in flows if src == prefix + "replacement"]
        self.assertNotEqual(replacement, prefix + "copied")
        self.assertCountEqual(flows, [
            (prefix + "input", "go_flows", prefix + "copied", 3),
            (prefix + "copied", "go_flows", prefix + "saved", 4),
            (prefix + "replacement", "go_flows", replacement, 5),
            (replacement, "go_flows", "return:go:api.go.earlier", 7),
        ])

    def test_map_range_across_factory_local_edits(self):
        self.check_pointer_edits(imported=False, factory_locals=self.factory_local_edits)

    def test_imported_map_range_across_factory_local_edits(self):
        self.check_pointer_edits(imported=True, factory_locals=self.factory_local_edits)

    def test_map_range_flows_only_to_named_value(self):
        edges = go_analysis.compile_files({"api.go": b"""package rates
type Prices map[int]int
func read(items Prices, list []int) {
    var key, value int
    for key, value = range items {}
    for key, _ = range items {}
    for key = range items {}
    for _, value = range list {}
    _, _ = key, value
}
"""})
        prefix = "value:go:api.go.read:"
        self.assertCountEqual(edges["api.go"], [(prefix + "items", "go_flows", prefix + "value", 5)])

    def check_pointer_edits(self, *, imported, intermediate=None, competing=False,
                            direct_receivers=None, bound_receivers=None, factory_returns=None,
                            factory_locals=None):
        if factory_returns or factory_locals:
            bound_receivers = ("range makeItems(items)",) * 3
        if direct_receivers:
            intermediate = "*Intermediate"
            competing = True
        methods = """
type Retail struct{}
func (*Retail) Price(count, fee int) int { return count + fee }
"""
        wholesale = """
type Wholesale struct{}
func (*Wholesale) Price(quantity, tax int) int { return quantity + tax }
"""

        def wrapper(inner, outer):
            declaration = f"type Intermediate struct {{ {inner} }}\n" if outer else ""
            return declaration + f"type Wrapper struct {{ {outer or inner} }}\n"

        api = """package rates
func Bound(w Wrapper, units, extra int) int {
    return w.Price(units, extra)
}
func Pointer(wPtr *Wrapper, units, extra int) int {
    return ((*Wrapper).Price)(wPtr, units, extra)
}
func Value(w Wrapper, units, extra int) int {
    /*😀*/ return (Wrapper.Price)(w, units, extra)
}
func makeWrapper() Wrapper { return Wrapper{} }
func Temporary(units, extra int) int {
    /*😀*/ return makeWrapper().Price(units, extra)
}
func makeWrapperPtr() *Wrapper { return &Wrapper{} }
func TemporaryPtr(units, extra int) int {
    return makeWrapperPtr().Price(units, extra)
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "repos"
            digests = {}
            for repo, suffix in (("shop", ""), ("sibling", "// sibling\n")):
                (root / repo).mkdir(parents=True)
                source = root / repo / "api.go"
                source.write_text(api + suffix)
                digests[repo] = hashlib.sha256(source.read_bytes()).hexdigest()
            has_factory = "range makeItems(items)" in (bound_receivers or ())
            factory_lines = (22,) if has_factory else ()
            sibling_field = "Intermediate" if intermediate else None
            (root / "sibling/rates.go").write_text(
                "package rates" + methods + wrapper("Retail", sibling_field)
            )
            if competing:
                methods += wholesale
            shop_batch, method_file, header = self.setup_shop_rates(root / "shop", methods, imported)
            package = "pricing." if imported else ""
            retail = package + "Retail"
            if competing:
                header += f"type Alternate struct {{ {package}Wholesale }}\n"
                both = intermediate + "; *Alternate"
            if bound_receivers:
                states = [(retail, None, None, "Retail")] * 3
            elif direct_receivers:
                states = [(retail, both, receiver, "Wrapper" if receiver else None)
                          for receiver in direct_receivers]
            elif competing:
                states = [(retail, intermediate, None, "Retail"), (retail, both, None, None),
                          (retail, intermediate, None, "Retail")]
            else:
                states = [(field, intermediate, None, "Retail")
                          for field in ("*" + retail, retail, "*" + retail)]
            database = Path(tmp) / "index.db"
            db = sqlite3.connect(database)
            self.addCleanup(db.close)

            for step, (embedded, outer, receiver, winner) in enumerate(states):
                with self.subTest(step=step, embedded=embedded, outer=outer, receiver=receiver):
                    declaration = ""
                    if receiver:
                        declaration = (f"func ({receiver}) Price(amount, surcharge int) int "
                                       "{ return amount + surcharge }\n")
                    bound = bound_receivers[step] if bound_receivers else "w"
                    range_clause = bound if bound.startswith("range ") else None
                    map_range = range_clause is not None
                    map_local = map_range or bound == "local := items[0]"
                    if map_local:
                        bound = "local"
                    # Neither map lookup is addressable, but *Wrapper already has the method.
                    addressable = bound in ("w", "local", "[]Wrapper")
                    pointer_lookup = bound == "map[int]*Wrapper"
                    factory_result, depends_on_input = factory_returns[step] if factory_returns else self.identity_map
                    local_rhs = None
                    overwrite = ""
                    previous_lines = factory_lines
                    if factory_locals:
                        local_rhs, overwrite, depends_on_input = factory_locals[step]
                        factory_lines = tuple(range(23, 25 + overwrite.count("\n")))
                        factory_result = "map[int]Wrapper{0: copied}"
                    if bound_receivers:
                        previous_digest = digests["shop"]
                        caller = api
                        if map_local:
                            caller = api.replace("Bound(w Wrapper,", "Bound(items map[int]Wrapper,")
                        elif bound in ("[]Wrapper", "map[int]Wrapper", "map[int]*Wrapper"):
                            caller = api.replace("Bound(w Wrapper,", f"Bound(items {bound},")
                            bound = "items[0]"
                        source = root / "shop/api.go"
                        if map_range:
                            caller = caller.replace("return w.Price(units, extra)", f"""for _, local := {range_clause} {{
        return local.Price(units, extra)
    }}
    return 0""")
                        else:
                            initializer = "items[0]" if map_local else "makeWrapper()"
                            assignment = f"local := {initializer}\n    " if bound == "local" else ""
                            caller = caller.replace("return w.Price", f"{assignment}return {bound}.Price")
                        if has_factory:
                            body = f" return {factory_result} "
                            if local_rhs:
                                body = f"\n    copied := {local_rhs}\n{overwrite}    return {factory_result}\n"
                            caller += ("func makeItems(input map[int]Wrapper) map[int]Wrapper "
                                       f"{{{body}}}\n")
                        source.write_text(caller)
                        digests["shop"] = hashlib.sha256(source.read_bytes()).hexdigest()
                    if not bound_receivers or step == 0:
                        rates = header + wrapper(embedded, outer) + declaration
                        (root / "shop/rates.go").write_text(rates)
                    with patch.object(
                        go_analysis, "compile_files", wraps=go_analysis.compile_files
                    ) as compile_go:
                        result = engine.index(db, root, go=True)
                    self.assertEqual(result["errors"], [])
                    batches = [shop_batch]
                    if step == 0:
                        batches.append({"sibling/api.go", "sibling/rates.go"})
                        shop = self.scoped(database, "shop")
                        sibling = self.scoped(database, "sibling")
                        baseline = self.snapshot(sibling)
                    self.assertCountEqual([set(c.args[0]) for c in compile_go.call_args_list], batches)
                    self.assertEqual(result["reindexed"], sum(map(len, batches)))
                    self.assertEqual(self.snapshot(sibling), baseline)
                    if step and bound_receivers:
                        for line in (3, *set(previous_lines + factory_lines)):
                            with self.assertRaises(ValueError):
                                graph.run(shop, "get_evidence", path="shop/api.go", line=line,
                                          digest=previous_digest)
                    if direct_receivers:
                        value_method = receiver == "Wrapper"
                    else:
                        value_method = intermediate == "*Intermediate" or embedded.startswith("*")
                    self.check_pointer_sites(shop, "shop", digests["shop"],
                                             value_method, method_file, competing=competing,
                                             winner=winner, bound=bound, addressable=addressable,
                                             pointer_lookup=pointer_lookup, map_local=map_local,
                                             map_range=map_range, has_factory=has_factory,
                                             factory_result=factory_result, depends_on_input=depends_on_input,
                                             local_rhs=local_rhs, overwrite=overwrite,
                                             caller_bytes=caller.encode() if factory_locals else b"",
                                             via_factory=range_clause == "range makeItems(items)")
                    self.check_pointer_sites(sibling, "sibling", digests["sibling"], False,
                                             "sibling/rates.go")
                    self.assertIsNone(shop.execute(
                        "SELECT 1 FROM edges WHERE path LIKE 'sibling/%'"
                    ).fetchone())
                    for line in (3, 6, 9, 13, 17):
                        with self.assertRaises(ValueError):
                            graph.run(shop, "get_evidence", path="sibling/api.go", line=line,
                                      digest=digests["sibling"])
                    shop_lines = (3, 4, 7, 10, 14, 18) if bound == "local" else (3, 6, 9, 13, 17)
                    if map_range:
                        shop_lines = (3, 4, 9, 12, 16, 20)
                    for line in (*shop_lines, *factory_lines):
                        with self.assertRaises(ValueError):
                            graph.run(sibling, "get_evidence", path="shop/api.go", line=line,
                                      digest=digests["shop"])
                    self.check_rebuild(db, root)

    def check_consumed_arms(self, view, ref, factory, local, expected):
        lines = self.consumed_arms.splitlines()
        param = f"value:{factory}:input"
        intermediates = set()
        cited = set()
        for line, saved in ((25, "left"), (30, "right")):
            (intermediate,), = view.execute(
                "SELECT dst FROM edges WHERE path=? AND src=? AND line=? AND rel='go_flows'",
                (ref["path"], param, line),
            )
            self.assertTrue(intermediate.startswith(f"value:{factory}:copied@"))
            intermediates.add(intermediate)
            saved_node = f"value:{factory}:{saved}"
            for start, end, site in ((param, intermediate, line), (intermediate, saved_node, line + 1)):
                cited.add(site)
                site_ref = dict(ref, line=site)
                evidence = graph.run(view, "get_evidence", **site_ref)
                self.assertEqual(evidence["untrusted_excerpt"], lines[site - 24])
                expected.append((start, "go_flows", end, site))
                self.check_paths(view, site_ref, start, end, ["go_flows"])
            self.check_paths(view, ref, intermediate, local, [])
        self.assertEqual(len(intermediates), 2)
        return cited

    def check_pointer_sites(self, view, repo, digest, value_method, method_file,
                            *, competing=False, winner="Retail", bound="w", addressable=True,
                            pointer_lookup=False, map_local=False, map_range=False,
                            has_factory=False, via_factory=False,
                            factory_result="input", depends_on_input=True, local_rhs=None, overwrite="",
                            caller_bytes=b""):
        implementations = [("Retail", "count", "fee")]
        if competing:
            implementations.append(("Wholesale", "quantity", "tax"))
            implementations.append(("Wrapper", "amount", "surcharge"))
        expected = []
        samples = []
        bound_factory = "makeWrapper" if not map_local and bound in ("local", "makeWrapper()") else None
        bound_line = 4 if bound == "local" else 3
        shift = 3 if map_range else bound_line - 3
        for name, line, call, factory_name in (
            ("Bound", bound_line, f"{bound}.Price(units, extra)", bound_factory),
            ("Pointer", 6 + shift, "((*Wrapper).Price)(wPtr, units, extra)", None),
            ("Value", 9 + shift, "(Wrapper.Price)(w, units, extra)", None),
            ("Temporary", 13 + shift, "makeWrapper().Price(units, extra)", "makeWrapper"),
            ("TemporaryPtr", 17 + shift, "makeWrapperPtr().Price(units, extra)", "makeWrapperPtr"),
        ):
            ref = dict(path=f"{repo}/api.go", line=line, digest=digest)
            prefix = "/*😀*/ " if name in ("Value", "Temporary") else ""
            excerpt = graph.run(view, "get_evidence", **ref)["untrusted_excerpt"]
            indent = "        " if map_range and name == "Bound" else "    "
            self.assertEqual(excerpt, f"{indent}{prefix}return {call}")
            caller = f"go:{repo}/api.go.{name}"
            if name == "Bound":
                lookup_ref = dict(ref, line=3)
                src, dst = f"value:{caller}:items", f"value:{caller}:local"
                if map_local:
                    assignment = graph.run(view, "get_evidence", **lookup_ref)
                    iterable = "makeItems(items)" if via_factory else "items"
                    header = f"    for _, local := range {iterable} {{" if map_range else "    local := items[0]"
                    self.assertEqual(assignment["untrusted_excerpt"], header)
                    if not via_factory:
                        expected.append((src, "go_flows", dst, 3))
                if has_factory:
                    factory = f"go:{repo}/api.go.makeItems"
                    param, result = f"value:{factory}:input", f"return:{factory}"
                    body_ref = dict(ref, line=23 if local_rhs else 22)
                    input_read = depends_on_input
                    param_target = result
                    body_excerpt = ("func makeItems(input map[int]Wrapper) map[int]Wrapper "
                                    f"{{ return {factory_result} }}")
                    if local_rhs:
                        param_target = f"value:{factory}:copied"
                        body_excerpt = f"    copied := {local_rhs}"
                        return_ref = dict(ref, line=24 + overwrite.count("\n"))
                        return_source = param_target
                        cited = set()
                        multi = overwrite in (self.multi_shadow_guard, self.multi_outer_guard)
                        if multi or overwrite in (self.shadow_guard, self.outer_guard):
                            input_read = True
                            guard_line = 25 if multi else 24
                            cited.add(guard_line)
                            guard_ref = dict(ref, line=guard_line)
                            self.assertEqual(
                                graph.run(view, "get_evidence", **guard_ref)["untrusted_excerpt"],
                                overwrite.splitlines()[guard_line - 24],
                            )
                            branch = caller_bytes.index(b"if ", caller_bytes.index(b"copied :="))
                            if overwrite in (self.shadow_guard, self.multi_shadow_guard):
                                binding = f"{param_target}@{branch + len('if ')}"
                            else:
                                binding = f"value:{factory}:chosen"
                                return_source = f"{param_target}@{branch}"
                                self.check_paths(view, ref, param_target, result, [])
                            expected.append((param_target, "go_flows", binding, guard_line))
                            self.check_paths(view, guard_ref, param_target, binding, ["go_flows"])
                            self.check_paths(view, ref, binding, dst, [])
                            if multi:
                                fallback, alt = f"value:{factory}:fallback", f"value:{factory}:alt"
                                expected.append((fallback, "go_flows", alt, guard_line))
                                self.check_paths(view, guard_ref, fallback, alt, ["go_flows"])
                                for start, end in ((param_target, alt), (fallback, binding),
                                                   (src, alt), (fallback, dst)):
                                    self.check_paths(view, ref, start, end, [])
                        if overwrite == self.consumed_arms:
                            cited = self.check_consumed_arms(view, ref, factory, dst, expected)
                        for unused in set(range(24, return_ref["line"])) - cited:
                            with self.assertRaises(ValueError):
                                graph.run(view, "get_evidence", **dict(ref, line=unused))
                        self.assertEqual(
                            graph.run(view, "get_evidence", **return_ref)["untrusted_excerpt"],
                            f"    return {factory_result}",
                        )
                        expected.append((return_source, "go_flows", result, return_ref["line"]))
                        self.check_paths(view, return_ref, return_source, result, ["go_flows"])
                    if input_read:
                        self.assertEqual(graph.run(view, "get_evidence", **body_ref)["untrusted_excerpt"],
                                         body_excerpt)
                        expected.append((param, "go_flows", param_target, body_ref["line"]))
                    else:
                        # A constant or overwritten input has no edge to cite.
                        with self.assertRaises(ValueError):
                            graph.run(view, "get_evidence", **body_ref)
                    self.check_paths(view, body_ref, param, param_target,
                                     ["go_flows"] if input_read else [])
                    for start, relation, end in (
                        (caller, "go_calls", factory),
                        (src, "go_flows", param),
                        (result, "go_returns", dst),
                    ):
                        if via_factory:
                            expected.append((start, relation, end, 3))
                        self.check_paths(view, lookup_ref, start, end, [relation] if via_factory else [])
                chain = ["go_flows"] if map_local else []
                hops = None
                if via_factory:
                    chain = []
                    if depends_on_input:
                        hops = [(src, param, 3), (param, param_target, body_ref["line"])]
                        if local_rhs:
                            hops.append((param_target, result, return_ref["line"]))
                        hops.append((result, dst, 3))
                        chain = ["go_flows"] * (len(hops) - 1) + ["go_returns"]
                self.check_paths(view, lookup_ref, src, dst, chain, hops=hops)
            if factory_name:
                factory = f"go:{repo}/api.go.{factory_name}"
                factory_ref = ref
                if name == "Bound" and bound == "local":
                    factory_ref = dict(ref, line=3)
                    assignment = graph.run(view, "get_evidence", **factory_ref)
                    self.assertEqual(assignment["untrusted_excerpt"], "    local := makeWrapper()")
                    src, dst = f"return:{factory}", f"value:{caller}:local"
                    expected.append((src, "go_returns", dst, 3))
                    self.check_paths(view, factory_ref, src, dst, ["go_returns"])
                expected.append((caller, "go_calls", factory, factory_ref["line"]))
                self.check_paths(view, factory_ref, caller, factory, ["go_calls"])
            resolved = winner is not None and (
                value_method or name in ("Pointer", "TemporaryPtr")
                or (name == "Bound" and (pointer_lookup or addressable))
            )
            if not resolved:
                column = 19 if prefix else 12
                samples.append(dict(ref, column=column, name="Price", reason="no_declaration"))
            for receiver, first, second in implementations:
                path = f"{repo}/rates.go" if receiver == "Wrapper" else method_file
                target = f"go:{path}.{receiver}.Price"
                selected = resolved and receiver == winner
                for src, rel, dst in (
                    (caller, "go_calls", target),
                    (f"value:{caller}:units", "go_flows", f"value:{target}:{first}"),
                    (f"value:{caller}:extra", "go_flows", f"value:{target}:{second}"),
                    (f"return:{target}", "go_returns", f"return:{caller}"),
                ):
                    if selected:
                        expected.append((src, rel, dst, line))
                    self.check_paths(view, ref, src, dst, [rel] if selected else [])
            for arg in ("units", "extra"):
                chain = ["go_flows", "go_flows", "go_returns"]
                self.check_paths(view, ref, f"value:{caller}:{arg}", f"return:{caller}",
                                 chain if resolved else [])
        self.assertCountEqual(view.execute(
            "SELECT src, rel, dst, line FROM edges WHERE path=? AND rel GLOB 'go_*'",
            (f"{repo}/api.go",),
        ), expected)
        self.assertEqual(graph.run(view, "index_status")["go_unresolved_calls"],
                         dict(count=len(samples), samples=samples, truncated=False))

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
