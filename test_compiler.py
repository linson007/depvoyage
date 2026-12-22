import importlib.util
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import graph
import ts_analysis

INSTALLED = (
    shutil.which("node")
    and (ts_analysis.SCRIPT.parent / "node_modules/typescript").exists()
    and importlib.util.find_spec("tree_sitter_typescript")
)

CALLER = """import { scale as adjust } from './units';
export function send(units: number) {
    const qty = adjust(units);
    if (qty > 0) fetch("https://wms.example/release", {body: String(qty)});
}
"""
SOURCE = "typescript:shop/send.ts.send"
CALLEE = "typescript:shop/units.ts.scale"
TARGET = "url:https://wms.example/release"


@unittest.skipUnless(INSTALLED, "Install compiler and language dependencies")
class CompilerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.shop = self.root / "shop"
        self.shop.mkdir()
        self.units = self.shop / "units.ts"
        self.units.write_text("export function scale(n: number) {return n*2;}")
        (self.shop / "send.ts").write_text(CALLER)
        (self.shop / "other.ts").write_text("export function scale(n: number) {return n;}")
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def refresh(self, git_mode=False):
        return engine.index(self.db, self.root, git_mode, typescript=True)

    def git(self, *args):
        subprocess.run(
            [
                "git",
                "-C",
                str(self.shop),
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

    def path(self, start, end):
        return graph.run(self.db, "find_path", node=start, end=end, direction="forward")

    def test_import_argument_result_and_scope(self):
        self.assertEqual(self.refresh()["errors"], [])
        fact = self.path(SOURCE, CALLEE)["evidence"][0]
        self.assertEqual((fact["provenance"], fact["evidence"]), ("compiler", "shop/send.ts:3"))
        self.assertFalse(self.path(SOURCE, "typescript:shop/other.ts.scale")["path_found"])
        result = self.path(f"value:{SOURCE}:units@2", TARGET)
        self.assertTrue(result["path_found"])
        self.assertIn("ts_returns", {f["relation"] for f in result["evidence"]})
        with patch.object(ts_analysis, "compile_files", side_effect=AssertionError):
            self.assertEqual(self.refresh()["reindexed"], 0)
        self.units.write_text("export function renamed(n: number) {return n*2;}")
        self.assertEqual(self.refresh()["reindexed"], 3)
        self.assertFalse(self.path(SOURCE, CALLEE)["path_found"])
        self.assertFalse(self.path(f"value:{SOURCE}:units@2", TARGET)["path_found"])

    def test_git_snapshot_rollback_and_delete(self):
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "initial")
        self.units.unlink()
        self.assertEqual(self.refresh(True)["reindexed"], 3)
        self.assertTrue(self.path(SOURCE, CALLEE)["path_found"])
        self.git("commit", "-qam", "remove callee")
        with patch.object(ts_analysis, "compile_files", side_effect=OSError), self.assertRaises(OSError):
            self.refresh(True)
        self.assertTrue(self.path(SOURCE, CALLEE)["path_found"])
        self.assertEqual(self.refresh(True)["removed"], 1)
        self.assertFalse(self.path(SOURCE, CALLEE)["path_found"])
        fresh = sqlite3.connect(":memory:")
        self.addCleanup(fresh.close)
        engine.index(fresh, self.root, True, typescript=True)
        for table in ("excerpts", "words", "edges", "files", "revisions"):
            query = f"SELECT * FROM {table}"
            self.assertCountEqual(self.db.execute(query).fetchall(), fresh.execute(query).fetchall())

    def test_reexport_and_isolation(self):
        other = self.root / "private"
        other.mkdir()
        (other / "numbers.ts").write_text("export function scale(n: number) {return n;}")
        self.units.write_text("export {scale} from '../private/numbers';")
        self.refresh()
        self.assertFalse(self.path(SOURCE, "typescript:private/numbers.ts.scale")["path_found"])
        self.units.write_text("export {scale} from './other';")
        self.refresh()
        self.assertTrue(self.path(SOURCE, "typescript:shop/other.ts.scale")["path_found"])
