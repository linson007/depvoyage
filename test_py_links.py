import sqlite3
import tempfile
import unittest
from pathlib import Path

import engine
import graph

CLIENT = """from .money import convert as normalize

def refund(total):
    amount = normalize(value=total)
    requests.post("https://billing.example/refund",json=amount)
"""
HELPER = """def convert(value):
    return value * 100
"""
CALLER = "python:shop/api.py.refund"
TARGET = "python:shop/money.py.convert"


class PythonLinks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.root = Path(tmp.name)
        self.folder = self.root / "shop"
        self.folder.mkdir()
        self.api = self.folder / "api.py"
        self.api.write_text(CLIENT)
        self.helper = self.folder / "money.py"
        self.helper.write_text(HELPER)
        self.refresh()

    def refresh(self):
        result = engine.index(self.db, self.root)
        self.assertEqual(result["errors"], [])
        return result["reindexed"]

    def link(self, start=CALLER, end=TARGET):
        return graph.run(self.db, "find_path", node=start, end=end, direction="forward")

    def test_both_sites(self):
        result = self.link()
        self.assertTrue(result["path_found"])
        edge = result["evidence"][0]
        self.assertEqual(edge["line"], 4)
        self.assertEqual(edge["definition"]["path"], "shop/money.py")
        self.assertIn(
            "def convert", graph.run(self.db, "get_evidence", **edge["definition"])["untrusted_excerpt"]
        )
        self.assertTrue(self.link("value:" + CALLER + ":total", "value:" + TARGET + ":value")["path_found"])
        self.assertTrue(self.link(TARGET, "url:https://billing.example/refund")["path_found"])
        slice_ = graph.run(
            self.db, "code_slice", node="url:https://billing.example/refund", direction="backward"
        )
        self.assertEqual({r["path"] for r in slice_["regions"]}, {"shop/api.py", "shop/money.py"})

    def test_reassigned_import_argument_and_result(self):
        self.api.write_text("""from .money import convert

def refund(order):
    total = order.old
    total = order.current
    amount = convert(total)
    requests.post("https://billing.example/refund", json=amount)
    amount = order.future
""")
        self.refresh()
        result = graph.run(
            self.db, "code_slice", node="url:https://billing.example/refund", direction="backward"
        )
        self.assertIn("order.current", str(result))
        self.assertNotIn("order.old", str(result))
        self.assertNotIn("order.future", str(result))
        links = {e["relation"] for e in result["evidence"] if e["line"] == 6}
        self.assertTrue({"py_argument", "py_result"} <= links)

    def test_annotated_import_result(self):
        source = CLIENT.replace("amount = normalize(value=total)", "amount: int = normalize(total)")
        source += "    amount = 0\n"
        self.api.write_text(source)
        self.refresh()
        result = graph.run(
            self.db, "code_slice", node="url:https://billing.example/refund", direction="backward"
        )
        edges = [e for e in result["evidence"] if e["relation"] == "py_result"]
        self.assertEqual(
            [(e["source"], e["target"], e["line"]) for e in edges],
            [(TARGET, f"value:{CALLER}:amount@4.4", 4)],
        )

        # A call in the annotation does not supply the assigned value.
        self.api.write_text(source.replace("int = normalize(total)", "normalize(total) = total"))
        self.refresh()
        self.assertFalse(self.link(TARGET, "url:https://billing.example/refund")["path_found"])

    def test_only_callee_changes(self):
        self.helper.write_text(HELPER.replace("convert", "renamed"))
        self.assertEqual(self.refresh(), 1)
        self.assertFalse(self.link()["path_found"])
        self.helper.write_text(HELPER.replace("value", "cents"))
        self.assertEqual(self.refresh(), 1)
        self.assertTrue(self.link()["path_found"])
        self.assertFalse(self.link("value:" + CALLER + ":total", "value:" + TARGET + ":value")["path_found"])
        self.helper.unlink()
        self.refresh()
        self.assertFalse(self.link()["path_found"])

    def test_alias_and_shadow(self):
        self.api.write_text(
            CLIENT.replace("from .money import convert as normalize", "import money as m").replace(
                "normalize(value=total)", "m.convert(total)"
            )
        )
        self.refresh()
        self.assertTrue(self.link()["path_found"])
        self.api.write_text(CLIENT.replace("refund(total)", "refund(total,normalize)"))
        self.refresh()
        self.assertFalse(self.link()["path_found"])
        self.api.write_text(CLIENT)
        self.refresh()
        graph.restrict(self.db, ["other"])
        self.assertFalse(self.link()["path_found"])
