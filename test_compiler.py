import importlib.util
import json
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

    def gaps(self):
        return graph.run(self.db, "index_status")["typescript_unresolved_calls"]

    def test_raw_gap_locations_follow_lf_excerpts(self):
        source = "// x\rmissing();\r\n  other();\n// unrelated"
        output = subprocess.check_output(
            ["node", str(ts_analysis.SCRIPT)], input=json.dumps({"sample.ts": source}).encode()
        )
        [(path, gaps)] = json.loads(output)["unresolved"]
        self.assertEqual(path, "sample.ts")
        self.assertEqual([(s["line"], s["column"]) for s in gaps["samples"]], [(1, 6), (2, 3)])

    def test_mixed_newline_gap_evidence(self):
        (self.shop / "send.ts").write_bytes(b"// header\r  missing();\r\n// unrelated")
        self.refresh()
        [site] = self.gaps()["samples"]
        self.assertEqual((site["line"], site["column"]), (2, 3))
        ref = {key: site[key] for key in ("path", "line", "digest")}
        excerpt = graph.run(self.db, "get_evidence", **ref)["untrusted_excerpt"]
        self.assertIn("missing()", excerpt)
        self.assertNotIn("unrelated", excerpt)

    def test_unresolved_refresh_and_evidence(self):
        self.units.unlink()
        self.refresh()
        gaps = self.gaps()
        self.assertEqual(gaps["count"], 3)
        self.assertEqual([s["name"] for s in gaps["samples"]], ["adjust", "fetch", "String"])
        site = gaps["samples"][0]
        self.assertEqual((site["line"], site["column"], site["reason"]), (3, 17, "no_declaration"))
        ref = {key: site[key] for key in ("path", "line", "digest")}
        self.assertIn("adjust(units)", graph.run(self.db, "get_evidence", **ref)["untrusted_excerpt"])
        self.assertFalse(self.path(SOURCE, CALLEE)["path_found"])
        self.units.write_text("export function scale(n: number) {return n;}")
        with patch.object(ts_analysis, "compile_files", side_effect=OSError), self.assertRaises(OSError):
            self.refresh()
        self.assertEqual(self.gaps(), gaps)
        self.refresh()
        self.assertTrue(self.path(SOURCE, CALLEE)["path_found"])
        self.assertEqual([s["name"] for s in self.gaps()["samples"]], ["fetch", "String"])
        (self.shop / "send.ts").write_text("export function send() {}")
        self.refresh()
        self.assertEqual(self.gaps(), {"count": 0, "samples": [], "truncated": False})
        with self.assertRaises(ValueError):
            graph.run(self.db, "get_evidence", **ref)
        engine.index(self.db, self.root)
        self.assertIsNone(self.gaps())

    def test_hidden_truncation_and_rebuild(self):
        hidden = self.root / "hidden"
        hidden.mkdir()
        (hidden / "secret.ts").write_text("confidential();\n" * 30)
        caller = self.shop / "send.ts"
        self.refresh()
        caller.rename(self.shop / "renamed.ts")
        self.refresh()
        fresh = sqlite3.connect(":memory:")
        self.addCleanup(fresh.close)
        engine.index(fresh, self.root, typescript=True)
        self.assertEqual(self.gaps(), graph.run(fresh, "index_status")["typescript_unresolved_calls"])
        (self.shop / "renamed.ts").unlink()
        self.refresh()
        graph.restrict(self.db, ["shop"])
        self.assertEqual(self.gaps(), {"count": 0, "samples": [], "truncated": False})
        self.assertFalse(graph.run(self.db, "index_status")["truncated"])

    def test_scoped_bounded_diagnostics(self):
        hidden = self.root / "hidden"
        hidden.mkdir()
        (hidden / "secret.ts").write_text("confidential();\n" * 30)
        (self.shop / "send.ts").write_text(
            "declare function external(): void;\nexternal(); handlers[key]('private argument');\n"
            + "missing(); " * 27
        )
        self.assertEqual(self.refresh()["errors"], [])
        self.assertEqual(self.gaps()["count"], 59)
        graph.restrict(self.db, ["shop"])
        status = graph.run(self.db, "index_status")
        self.assertNotIn("confidential", str(status))
        self.assertNotIn("hidden", str(status))
        self.assertNotIn("private argument", str(status))
        self.assertEqual(status["parse_errors"], 0)
        self.assertTrue(status["truncated"])
        gaps = self.gaps()
        self.assertTrue(gaps["truncated"])
        self.assertEqual(gaps["count"], 29)
        samples = gaps["samples"]
        self.assertEqual(len(samples), 25)
        self.assertEqual(samples[0]["reason"], "no_body")
        self.assertIsNone(samples[1]["name"])
        self.assertEqual(len({(s["line"], s["column"]) for s in samples}), 25)
        self.assertFalse(self.db.execute("SELECT 1 FROM edges WHERE rel='ts_calls'").fetchone())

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
