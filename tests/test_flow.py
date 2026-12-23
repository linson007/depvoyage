import ast
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from depvoyage import engine, flow, graph


class FlowTests(unittest.TestCase):
    def analyse(self, source):
        result = flow.analyse(ast.parse(source).body[0])
        self.nodes = {n["id"]: n for n in result["nodes"]}
        self.lines = {n["line"]: n for n in result["nodes"] if n["id"]}
        return result["regions"]

    def definitions(self, line):
        return {(v, self.nodes[n]["line"]) for v, n in self.lines[line]["definitions"]}

    def test_nested_join_and_kill(self):
        regions = self.analyse("""def f(q, paid, partial):
    x = q
    if paid:
        if partial:
            x = q - 1
        else:
            x = 0
    send(x)
    x = 12
    return x
    send(q)
""")
        self.assertEqual(self.definitions(8), {("x", 2), ("x", 5), ("x", 7)})
        self.assertEqual(self.definitions(10), {("x", 9)})
        self.assertNotIn(11, self.lines)
        self.assertEqual(self.lines[5]["controls"], [[self.lines[4]["id"], "true"]])
        self.assertEqual(self.lines[7]["controls"], [[self.lines[4]["id"], "false"]])
        self.assertEqual(self.lines[8]["controls"], [])
        self.assertEqual(len(regions), 2)
        self.assertEqual(regions[1]["parent"], self.lines[3]["id"])
        for r in regions:
            self.assertEqual(self.nodes[r["exit"]]["line"], 8)
            for n in self.nodes.values():
                for dst in n["successors"].values():
                    if (n["id"] in r["members"]) != (dst in r["members"]):
                        self.assertEqual(dst, r["entry"] if dst in r["members"] else r["exit"])

    def test_loop_and_early_return(self):
        self.analyse("""def f(x):
    if not x:
        return
    while x:
        x -= 1
        if x:
            continue
        break
    send(x)
""")
        self.assertEqual(self.definitions(5), {("x", 1), ("x", 5)})
        self.assertEqual(self.lines[9]["controls"], [[self.lines[2]["id"], "false"]])
        self.assertEqual(self.lines[7]["successors"]["jump"], self.lines[4]["id"])
        self.assertEqual(self.lines[8]["successors"]["jump"], self.lines[9]["id"])

    def test_for_zero_or_multiple_iterations(self):
        self.analyse("""def f(items):
    value: int = 0
    for value in items:
        consume(value)
    return value
""")
        self.assertEqual(self.definitions(4), {("value", 3)})
        self.assertEqual(self.definitions(5), {("value", 2), ("value", 3)})
        self.assertEqual(self.lines[4]["controls"][0][1], "true")

    def test_refresh_scope_and_limits(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            root = Path(tmp)
            path = root / "service/api.py"
            path.parent.mkdir()

            def compare():
                engine.index(db, root)
                with closing(sqlite3.connect(":memory:")) as fresh:
                    engine.index(fresh, root)
                    for table in ("files", "flows", "edges", "excerpts"):
                        query = f"SELECT * FROM {table} ORDER BY 1,2,3"
                        self.assertEqual(db.execute(query).fetchall(), fresh.execute(query).fetchall())

            path.write_text("def run(x):\n    send(x)\n")
            compare()
            args = dict(path="service/api.py", line=2)
            self.assertEqual(graph.run(db, "inspect_flow", **args)["name"], "run")
            path.write_text("def other(x):\n    for a, b in x: send(a)\n")
            compare()
            self.assertEqual(flow.inspect_flow(db, **args)["unsupported"], "For")
            path.rename(root / "new.py")
            compare()
            with self.assertRaises(ValueError):
                flow.inspect_flow(db, **args)
            (root / "new.py").unlink()
            compare()
            self.assertFalse(db.execute("SELECT * FROM flows").fetchall())
            path.write_text("def run(): pass")
            compare()
            graph.restrict(db, ["elsewhere"])
            request = dict(
                jsonrpc="2.0",
                method="tools/call",
                params=dict(name="inspect_flow", arguments=dict(path="service/api.py", line=1)),
            )
            self.assertIsNone(engine.dispatch(db, request))
            reply = engine.dispatch(db, dict(request, id=1))
            self.assertTrue(reply["result"]["isError"])
            self.assertNotIn("run", json.dumps(reply))
            with self.assertRaises(ValueError):
                graph.run(db, "inspect_flow", path="service/api.py", line=True)

    def test_bounded(self):
        tree = ast.parse("def f():\n" + "    pass\n" * 129)
        self.assertIn("statement limit", next(flow.graphs(tree))[-1])
