import importlib.util
import sqlite3
import unittest
from pathlib import Path

from depvoyage import engine, graph


@unittest.skipUnless(
    all(
        importlib.util.find_spec(m)
        for m in ("tree_sitter", "tree_sitter_java", "tree_sitter_go", "tree_sitter_typescript")
    ),
    "Requires language parsers",
)
class StructuredFlow(unittest.TestCase):
    def test_diamond_and_replacement(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        engine.index(db, Path(__file__).resolve().parents[1].joinpath("example"))
        samples = [
            ("java", "class Test {\nint run(int a){", "int x=a;", "}}"),
            ("ts", "// service\nfunction run(a:number){", "let x=a;", "}"),
            ("go", "package main\nfunc run(a int) int {", "x := a;", "}"),
        ]
        for ext, head, assignment, end in samples:
            with self.subTest(ext=ext):
                src = head + "\n" + assignment + "\nif (a>0) {\nx=1;\n} else {\nx=2;\n}\nreturn x;\n" + end
                path = f"app/run.{ext}"
                engine.store_file(db, path, src.encode(), "first")
                flow = graph.run(db, "inspect_flow", path=path, line=9)
                nodes = {n["id"]: n for n in flow["nodes"]}
                ret = next(n for n in nodes.values() if n["line"] == 9)
                self.assertEqual({nodes[i]["line"] for name, i in ret["definitions"] if name == "x"}, {5, 7})
                self.assertEqual(len(flow["regions"]), 1)
                self.assertEqual(next(n for n in nodes.values() if n["line"] == 7)["controls"][0][1], "false")
                engine.store_file(db, path, src.replace("x=1;", "return 1;").encode(), "second")
                flow = graph.run(db, "inspect_flow", path=path, line=9)
                self.assertEqual(len(next(n for n in flow["nodes"] if n["line"] == 9)["definitions"]), 1)
