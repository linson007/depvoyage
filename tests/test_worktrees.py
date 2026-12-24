"""Linked Git worktrees in managed workspace indexes."""

import json
import sqlite3
import subprocess
import sys
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from depvoyage import engine, web


class Worktrees(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "project"
        self.api = self.root / "api"
        self.link = self.root / "api feature"
        self.api.mkdir(parents=True)
        self.workspace = web.Workspace(self.base / "home", demo=False)
        self.git("init", "-q")
        self.git("symbolic-ref", "HEAD", "refs/heads/main")
        (self.api / "app.py").write_text('@app.get("/orders")\ndef primary(): pass')
        self.git("add", "app.py")
        self.git("commit", "-qm", "main")
        self.git("worktree", "add", "-qb", "feature/orders", str(self.link))
        (self.link / "app.py").write_text('@app.get("/orders")\ndef alternate(): pass')
        (self.link / "new.py").write_text("changed = True")
        self.git("add", ".", repo=self.link)
        self.git("commit", "-qm", "change", repo=self.link)
        (self.root / "caller.py").write_text('def call(): requests.get("http://api/orders")')

    def git(self, *args, repo=None):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(repo or self.api),
                "-c",
                "user.name=Tester",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            text=True,
        ).strip()

    def cli(self, *args):
        argv = ["depvoyage", *args, "--home", str(self.workspace.home)]
        with patch.object(sys, "argv", argv), redirect_stdout(StringIO()) as out:
            engine.main()
            return out.getvalue()

    def files(self, key):
        with closing(sqlite3.connect(self.workspace.home / (key + ".sqlite"))) as db:
            return {path for (path,) in db.execute("SELECT path FROM files")}

    def test_primary_switch_refresh_and_isolated_compare(self):
        key = self.workspace.add(self.root, {})["key"]
        self.assertEqual(self.files(key), {"caller.py", "api/app.py"})
        group = self.workspace.workspace_details(key)["worktrees"]["api"]
        self.assertEqual(group["active"], "api")
        self.assertEqual(group["members"][self.link.name]["branch"], "feature/orders")
        self.assertEqual(group["members"]["api"]["commit"], self.git("rev-parse", "HEAD"))
        self.assertIn("* api main", self.cli("worktrees", "list", "--root", str(self.root)))
        self.cli("worktrees", "select", "api", self.link.name, "--root", str(self.root))
        self.assertEqual(self.files(key), {"caller.py", "api feature/app.py", "api feature/new.py"})
        (self.link / "uncommitted.py").write_text("x=2")
        web.Workspace(self.workspace.home, demo=False).run("refresh", key, args={"repos": ["api"]})
        self.assertIn("api feature/uncommitted.py", self.files(key))
        with closing(sqlite3.connect(self.workspace.home / (key + ".sqlite"))) as db:
            self.assertTrue(db.execute("SELECT 1 FROM edges WHERE rel='http_client'").fetchone())
        before = self.workspace.workspace_details(key)
        report = json.loads(
            self.cli("compare", "api", "--base", "main", "--head", "feature/orders", "--root", str(self.root))
        )
        self.assertEqual(report["changed"], ["app.py", "new.py"])
        self.assertEqual(before, self.workspace.workspace_details(key))
        self.workspace.run("refresh", key)
        self.assertNotIn("api/app.py", self.files(key))

    def test_missing_selection_and_rollback(self):
        key = self.workspace.add(self.root, {})["key"]
        selection = {"switch": ["api", self.link.name]}
        with patch.object(engine, "store_parsed", side_effect=ValueError("failed")):
            with self.assertRaisesRegex(ValueError, "failed"):
                self.workspace.run("refresh", key, args=selection)
        self.assertEqual(self.workspace.workspace_details(key)["worktrees"]["api"]["active"], "api")
        self.workspace.run("refresh", key, args=selection)
        self.git("worktree", "remove", str(self.link))
        with self.assertRaisesRegex(ValueError, "missing"):
            self.workspace.run("refresh", key)
        self.assertIn("api feature/app.py", self.files(key))
        self.workspace.run("refresh", key, args={"switch": ["api", "api"]})
        self.assertIn("api/app.py", self.files(key))

    def test_ambiguous_linked_only_scope_and_detached(self):
        detached = self.root / "other"
        self.git("worktree", "add", "--detach", "-q", str(detached))
        scope = {"only": [self.link.name, detached.name]}
        with self.assertRaisesRegex(ValueError, "Multiple linked"):
            self.workspace.add(self.root, scope)
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch("depvoyage.folders.pick", return_value={"other"}),
        ):
            self.cli("init", str(self.root), "--only", self.link.name, "--only", "other", "--client", "none")
        key = next(iter(self.workspace.catalog_entries()))
        self.assertEqual(self.files(key), {"other/app.py"})
        group = self.workspace.workspace_details(key)["worktrees"][self.link.name]
        self.assertIsNone(group["members"]["other"]["branch"])
        with self.assertRaises(ValueError):
            self.workspace.run("refresh", key, args={"switch": [self.link.name, "api"]})
        direct = self.workspace.add(self.link, {})["key"]
        self.assertEqual(self.files(direct), {"app.py", "new.py"})

    def test_legacy_index_and_independent_clone(self):
        clone = self.root / "separate"
        self.git("clone", "-q", str(self.api), str(clone))
        key = self.workspace.add(self.root, {})["key"]
        with closing(sqlite3.connect(self.workspace.home / (key + ".sqlite"))) as db:
            db.execute("DELETE FROM metadata WHERE key='worktrees'")
            engine.index(db, self.root, code=True)
        self.assertIn("api feature/app.py", self.files(key))
        self.workspace.run("refresh", key)
        self.assertEqual(self.files(key), {"api/app.py", "caller.py", "separate/app.py"})
        with self.assertRaises(ValueError):
            self.workspace.run("refresh", key, args={"switch": ["api", "separate"]})

    def test_lost_marker_cannot_leak_unselected_files(self):
        key = self.workspace.add(self.root, {})["key"]
        (self.link / ".git").rename(self.link / "marker")
        with self.assertRaisesRegex(ValueError, "identity changed"):
            self.workspace.run("refresh", key)
        self.assertEqual(self.files(key), {"api/app.py", "caller.py"})

    def test_submodule_stays_independent(self):
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(self.api), "lib")
        key = self.workspace.add(self.root, {})["key"]
        trees = self.workspace.workspace_details(key)["worktrees"]
        self.assertEqual(set(trees), {"api", "api/lib"})
        self.assertIn("api/lib/app.py", self.files(key))
        self.workspace.run("refresh", key, args={"switch": ["api", self.link.name]})
        self.assertNotIn("api/lib/app.py", self.files(key))

    def test_nested_linked_worktree(self):
        nested = self.api / "trees" / "linked"
        nested.parent.mkdir()
        self.git("worktree", "move", str(self.link), str(nested))
        key = self.workspace.add(self.root, {})["key"]
        self.assertEqual(self.files(key), {"api/app.py", "caller.py"})
        self.workspace.run("refresh", key, args={"switch": ["api", "api/trees/linked"]})
        self.assertEqual(self.files(key), {"api/trees/linked/app.py", "api/trees/linked/new.py", "caller.py"})
