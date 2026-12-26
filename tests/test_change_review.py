"""Review selected Git content and read-only snapshots independently."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from depvoyage import engine, graph, web
from tests.test_hub import commit
from tests.test_team_workflow import request


class ChangeReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve() / "shop"
        self.root.mkdir()
        self.home = self.root.parent / "home"
        web.sample(self.root)
        self.refs = {p.name: commit(p, 1700000000) for p in self.root.iterdir()}
        self.api = self.root / "orders/api.py"
        key = web.Workspace(self.home, demo=False).add(self.root, {})["key"]
        self.db = self.home / (key + ".sqlite")

    def cli(self, *args, ok=True):
        p = subprocess.run(
            [sys.executable, "-m", "depvoyage", *args, "--home", str(self.home), "--workspace", "shop"],
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(p.returncode == 0, ok, p.stderr)
        self.assertNotIn("Traceback", p.stderr)
        return p.stdout

    def test_staged_deleted(self):
        original = self.api.read_bytes()
        self.api.unlink()
        subprocess.run(["git", "-C", self.api.parent, "add", "-u"], check=True)
        self.api.write_bytes(original)
        saved = self.db.read_bytes()
        result = json.loads(self.cli("review", "--staged", "--json"))
        self.assertEqual(result["deleted_paths"], ["orders/api.py"])
        self.assertEqual(result["before"]["totals"]["services"], 2)
        self.assertEqual(result["base_revisions"], self.refs)
        self.assertIn("order.cancelled", str(result["changes"]))
        self.assertEqual(self.db.read_bytes(), saved)
        self.assertEqual(json.loads(self.cli("review", "--json"))["changes"], [])
        self.assertIn("warehouse", self.cli("review", "--staged", "--explain"))

    def test_move_matches_staged_local_and_compact(self):
        destination = self.api.with_name("routes.py")
        self.api.rename(destination)
        subprocess.run(["git", "-C", self.api.parent, "add", "-A"], check=True)
        expected = [
            dict(
                route="route:POST /v1/orders/cancel", before="orders/api.py", after="orders/routes.py", line=1
            )
        ]
        for flags in ([], ["--staged"]):
            result = json.loads(self.cli("review", *flags, "--json"))
            self.assertEqual(result["route_moves"], expected)
            self.assertFalse([c for c in result["changes"] if c["relation"] == "handles"])
        self.assertIn("Moved", self.cli("review", "--explain"))
        workspace = web.Workspace(self.home, demo=False)
        workspace.run("refresh", self.db.stem)
        workspace.run("refresh", self.db.stem)
        with closing(sqlite3.connect(self.db)) as db:
            args = dict(paths=["orders/api.py", "orders/routes.py"], analysis_mode="compare")
            response = engine.dispatch(db, request(1, "review_change", **args), compact=True)
            indexed = json.loads(response["result"]["content"][0]["text"])
            self.assertEqual(indexed["route_moves"], expected)
            self.assertFalse([c for c in indexed["changes"] if c["relation"] == "handles"])
            self.assertFalse([c for c in indexed["removed_contracts"] if c["relation"] == "handles"])
            graph.restrict(db, ["orders"])
            hidden = graph.run(db, "review_change", **args)
            self.assertFalse(hidden["route_moves"])
            self.assertIn("baseline_unavailable", hidden["gaps"])

    def test_moved_route_negative_controls(self):
        for replacement in ("other service", "duplicate", "different method"):
            with self.subTest(replacement=replacement):
                path = self.root / "shipping" if replacement == "other service" else self.api.parent
                source = self.api.read_text()
                body = source.replace("app.post", "app.get") if replacement == "different method" else source
                self.api.unlink()
                (path / "new.py").write_text(body)
                if replacement == "duplicate":
                    (path / "duplicate.py").write_text(body)
                try:
                    result = json.loads(self.cli("review", "--json"))
                    self.assertEqual(result["route_moves"], [])
                    self.assertIn("removed_route", {c["category"] for c in result["changes"]})
                finally:
                    self.api.write_text(source)
                    (path / "new.py").unlink()
                    (path / "duplicate.py").unlink(missing_ok=True)

    def test_working_file(self):
        self.api.write_text("pass\n")
        (self.api.parent / "new.py").write_text("def read(): pass\n")
        result = json.loads(self.cli("review", "--repo", "orders", "--base", "main", "--json"))
        self.assertEqual(result["added_paths"], ["orders/new.py"])
        self.assertTrue(result["changes"])
        self.assertEqual(result["impact"]["totals"]["services"], 0)
        self.assertIn("shipping", self.cli("review", "--file", "orders/api.py", "--explain"))

    def test_mcp(self):
        with closing(sqlite3.connect(self.db)) as db:
            args = dict(
                paths=["orders/api.py"],
                requirement="Allow partial order cancellation",
                conditions=["paid", "before_dispatch"],
            )
            response = engine.dispatch(db, request(1, "review_change", **args), compact=True)
            report = json.loads(response["result"]["content"][0]["text"])
            self.assertEqual(report["policy"]["assessment"], "blocked")
            self.assertTrue(report["policy"]["checks"])
            self.assertEqual(report["impact"]["totals"]["services"], 2)
            graph.restrict(db, ["orders"])
            report = graph.run(db, "review_change", **args)
            self.assertEqual(report["impact"]["totals"]["services"], 0)
            self.assertNotIn("warehouse/", str(report))
            self.assertNotIn("carrier.example", str(report))
            for invalid in (
                dict(paths=[]),
                dict(paths=["orders/api.py"], conditions=["paid"]),
                dict(paths=["x"], base="main"),
            ):
                with self.assertRaises(ValueError):
                    graph.run(db, "review_change", **invalid)

    def test_paths_and_policy(self):
        report = json.loads(self.cli("review_change", "orders/api.py", "shipping/listener.py"))
        self.assertEqual(len(report["paths"]), 2)
        text = self.cli(
            "review",
            "--file",
            "orders/api.py",
            "--requirement",
            "Allow partial order cancellation",
            "--conditions",
            "paid",
            "--conditions",
            "before_dispatch",
            "--explain",
        )
        self.assertIn("blocked", text)
        self.assertIn("partners/", text)
        self.assertIn("No tests were executed", text)
        self.api.unlink()
        self.api.symlink_to(self.root / "shipping/listener.py")
        for path in ("../file.py", "orders/api.py", "orders/missing.py", "orders/.git/test.py"):
            self.cli("review", "--file", path, ok=False)

    def test_removal_preview(self):
        text = self.cli(
            "review",
            "--file",
            "orders/api.py",
            "--requirement",
            "Allow partial order cancellation",
            "--remove",
            "topic:order.cancelled",
        )
        self.assertIn("Proposed removal", text)
        self.assertIn("Review with `warehouse`", text)
        self.cli("review", "--remove", "topic:order.cancelled", ok=False)

    def test_templates(self):
        for client in ("codex", "cursor", "claude", "copilot"):
            text = self.cli("connect", "--instructions", client)
            self.assertIn("review_change", text)
            self.assertIn("file_at", text)
            focused = self.cli("connect", "--review-tools", "--instructions", client)
            self.assertIn("get_evidence", focused)
            self.assertIn("search_code", focused)
            for tool in graph.FUNCTIONS.keys() - graph.REVIEW_TOOLS:
                self.assertNotIn(tool, focused.split())
        self.assertFalse((self.root / "AGENTS.md").exists())
