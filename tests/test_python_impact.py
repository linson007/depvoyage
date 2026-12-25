import json
import sqlite3
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.benchmark_holdout import review
from depvoyage import engine, graph

CLIENT = """class Client:
    def __enter__(self):
        return self
    def post(self):
        pass
"""


class PythonImpact(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.shop = self.root / "shop"
        self.shop.mkdir()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.api = self.shop / "api.py"
        self.client = self.shop / "client.py"
        self.client.write_text(CLIENT)

    def index(self, git=False):
        result = engine.index(self.db, self.root, git)
        self.assertEqual(result["errors"], [])
        return result["reindexed"]

    def impact(self, symbol="Client.post"):
        return graph.run(self.db, "python_impact", path="shop/client.py", symbol=symbol)

    def test_explicit_src_import_stays_in_checkout(self):
        for name in ("shop", "other"):
            folder = self.root / name / "src"
            folder.mkdir(parents=True)
            (folder / "client.py").write_text(CLIENT)
        self.api.write_text("from src.client import Client\ndef send(): Client().post()\n")
        self.index()

        def callers(repo, symbol):
            return graph.run(
                self.db, "python_impact", path=f"{repo}/src/client.py", symbol=symbol
            )["referencing_files"]

        for symbol in ("Client", "Client.post"):
            self.assertEqual(callers("shop", symbol), ["shop/api.py"])
            self.assertEqual(callers("other", symbol), [])
        self.assertEqual(self.impact()["files"], [])
        self.api.write_text("def send(): pass\n")
        self.index()
        self.assertEqual(callers("shop", "Client.post"), [])
        self.assertFalse(self.db.execute("SELECT 1 FROM bindings WHERE role='alias_class'").fetchone())

    def test_receiver_evidence(self):
        self.api.write_text("""from .client import Client as C
from . import client as lib

def send(client: C):
    client.post()
    local = lib.Client()
    local.post()
    with C() as session:
        session.post()
    C().post()
""")
        self.index()
        result = self.impact()
        self.assertEqual(result["files"], ["shop/api.py"])
        self.assertEqual([r["line"] for r in result["evidence"]], [5, 7, 9, 10])
        for row in result["evidence"]:
            self.assertEqual(row["source"], "python:shop/api.py.send")
            self.assertEqual(row["provenance"], "inferred")
            self.assertEqual(row["definition"]["line"], 4)
        path = graph.run(self.db, "find_path", node="python:shop/api.py.send", end=result["target"])
        self.assertTrue(path["path_found"])
        classes = self.impact("Client")
        self.assertEqual({r["relation"] for r in classes["evidence"]}, {"imports_symbol", "py_calls"})
        self.assertEqual(classes["referencing_files"], ["shop/api.py"])
        self.assertEqual(classes["import_only_files"], [])
        self.client.write_text(CLIENT.replace("return self", "return Foreign()"))
        self.assertEqual(self.index(), 1)
        self.assertEqual([r["line"] for r in self.impact()["evidence"]], [5, 7, 10])
        self.client.unlink()
        self.index()
        self.assertFalse(self.impact()["files"])

    def test_unproven_or_shadowed_receivers(self):
        self.api.write_text("""from .client import Client

def make(factory):
    x = factory()
    x.post()
    v = Client()
    v = factory()
    v.post()
    a.post()
    a = Client()
    if factory:
        b = Client()
    b.post()
    with Client() as temp:
        pass
    temp.post()

def shadow(Client):
    Client().post()

def deleted(x: Client):
    del x
    x.post()
""")
        self.index()
        self.assertFalse(self.impact()["evidence"])
        self.api.write_text("from .client import Client\ndef f(): Client().post()\n")
        for invalid in [
            CLIENT + CLIENT,
            CLIENT + "Client = Other\n",
            CLIENT + "    post = other\n",
            CLIENT + "    def post(self): pass\n",
            "@replace\n" + CLIENT,
        ]:
            self.client.write_text(invalid)
            self.index()
            self.assertFalse(self.impact()["evidence"])

    def test_async_and_restricted_mcp(self):
        self.client.write_text(CLIENT.replace("def __enter__", "async def __aenter__"))
        self.api.write_text("""from .client import Client
async def send():
    async with Client() as c:
        c.post()
    with Client() as c2:
        c2.post()
""")
        other = self.root / "other"
        other.mkdir()
        (other / "api.py").write_text(self.api.read_text())
        (other / "client.py").write_text(self.client.read_text())
        self.index()
        self.assertEqual([r["line"] for r in self.impact()["evidence"]], [4])
        graph.restrict(self.db, ["shop"])
        request = {
            "jsonrpc": "2.0",
            "id": 4,
            "method": "tools/call",
            "params": {
                "name": "python_impact",
                "arguments": {"path": "shop/client.py", "symbol": "Client.post"},
            },
        }
        reply = engine.dispatch(self.db, request)["result"]
        self.assertEqual(json.loads(reply["content"][0]["text"])["files"], ["shop/api.py"])
        self.assertFalse(
            graph.run(self.db, "python_impact", path="other/client.py", symbol="Client.post")["files"]
        )
        with self.assertRaises(ValueError):
            self.impact("Client.*")

    def test_git_review(self):
        def commit():
            for args in (["add", "-A"], ["commit", "-qm", "change"]):
                subprocess.run(
                    [
                        "git",
                        "-C",
                        self.shop,
                        "-c",
                        "user.name=Test",
                        "-c",
                        "user.email=test@example.org",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ],
                    check=True,
                )

        subprocess.run(["git", "-C", self.shop, "init", "-q"], check=True)
        self.api.write_text("if TYPE_CHECKING:\n    from .client import Client\n")
        commit()
        self.index(True)
        self.assertEqual(self.impact("Client")["evidence"][0]["line"], 2)
        self.assertEqual(review(self.db, "shop/client.py", CLIENT, "\n" + CLIENT), ([], set()))
        self.assertEqual(
            review(self.db, "shop/client.py", CLIENT, CLIENT.replace("pass", "return 2")),
            (["Client", "Client.post"], {"shop/api.py"}),
        )
        self.api.rename(self.shop / "renamed.py")
        commit()
        self.index(True)
        self.assertEqual(self.impact("Client")["files"], ["shop/renamed.py"])
        (self.shop / "renamed.py").unlink()
        commit()
        self.index(True)
        self.assertEqual(self.impact("Client")["files"], [])

    def test_module_qualified_class_use_and_seed_dependencies(self):
        self.api.write_text("""from . import client as remote

def accepts(x):
    return isinstance(x, remote.Client)

def send():
    return remote.Client().post()

def shadow(x, isinstance):
    return isinstance(x, remote.Client)
""")
        (self.shop / "unused.py").write_text("from .client import Client\n")
        self.index()
        result = self.impact("Client")
        self.assertEqual(result["referencing_files"], ["shop/api.py"])
        self.assertEqual(result["import_only_files"], ["shop/unused.py"])
        self.assertEqual([e["line"] for e in result["evidence"] if e["relation"] == "type_check"], [4])
        outgoing = graph.run(self.db, "python_impact", path="shop/api.py", symbol="send")
        self.assertEqual(outgoing["dependency_files"], ["shop/client.py"])
        self.assertEqual(outgoing["files"], [])
        self.assertEqual({e["relation"] for e in outgoing["dependencies"]}, {"py_receiver", "py_calls"})
        self.assertEqual(review(self.db, "shop/client.py", CLIENT, "", focused=True)[1], {"shop/api.py"})
        self.assertEqual(
            review(self.db, "shop/api.py", self.api.read_text(), "", focused=True)[1], {"shop/client.py"}
        )
        self.client.unlink()
        self.index()
        self.assertFalse(
            graph.run(self.db, "python_impact", path="shop/api.py", symbol="send")["dependency_files"]
        )

    def test_bounded_references(self):
        self.api.write_text("from .client import Client\n" * 105)
        self.index()
        result = self.impact("Client")
        self.assertEqual(len(result["evidence"]), 100)
        self.assertTrue(result["truncated"])
