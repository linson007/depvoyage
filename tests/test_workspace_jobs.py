"""Exercise real managed indexes with independent readers and writers."""

import sqlite3
import sys
import threading
import time
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from depvoyage import engine, jobs, staging, web


class WorkspaceTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.home = base / "private"
        self.root = base / "sources"
        for repo in ("api", "batch", "consumer", "api/library"):
            (self.root / repo / ".git").mkdir(parents=True)
        self.api = self.root / "api/service.py"
        self.api.write_text('@app.get("/orders")\ndef orders(): pass')
        self.batch = self.root / "batch/send.py"
        self.batch.write_text('def send(): requests.get("http://api/orders")')
        self.lib = self.root / "api/library/a.py"
        self.lib.write_text("a=0")
        self.workspace = web.Workspace(self.home, demo=False)
        self.key = self.workspace.add(self.root, {})["key"]
        self.path = self.home / (self.key + ".sqlite")

    def wait(self):
        for _ in range(400):
            state = self.workspace.run("job", self.key)
            if state["state"] != "running":
                return state
            time.sleep(0.025)
        self.fail("Worker did not finish")

    def test_skipped_formats_on_full_refresh(self):
        for name in ("api/a.PNG", "batch/b.png", "api/archive.tar.gz", "api/.hidden", "README"):
            (self.root / name).touch()
        (self.root / "batch/build").mkdir()
        (self.root / "batch/build/ignored.png").touch()
        self.workspace.run("refresh", self.key)
        skipped = self.workspace.run("summary", self.key)["status"]["native"]["skipped"]
        self.assertEqual(skipped["unsupported_files"], 5)
        self.assertEqual(
            skipped["unsupported_files_by_extension"], {".png": 2, ".gz": 1, "(no extension)": 2}
        )
        self.assertEqual(skipped["folders"]["build"], 1)

    def test_upgrade_legacy_index_and_preserve_other_timestamps(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA journal_mode=DELETE")
            db.execute("DELETE FROM metadata WHERE key IN ('checkout_times','full_refresh')")
            db.execute("UPDATE metadata SET value='2025-01-01T00:00:00Z' WHERE key='refreshed_at'")
            db.commit()
        self.workspace.run("refresh", self.key, args={"repos": ["batch"]})
        details = self.workspace.workspace_details(self.key)
        self.assertEqual(details["indexed"], "2025-01-01T00:00:00Z")
        self.assertEqual(details["times"]["api"], details["indexed"])
        self.assertNotEqual(details["times"]["batch"], details["indexed"])
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))

    def test_foreign_commit_while_parsing_rejects_stale_stage(self):
        original = staging.prepare_file

        def intervene(*args):
            with closing(sqlite3.connect(self.path, timeout=0)) as db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES('external', 'change')")
                db.commit()
            return original(*args)

        self.api.write_text("def newer(): pass")
        with (
            patch.object(staging, "prepare_file", intervene),
            self.assertRaisesRegex(ValueError, "Another writer"),
        ):
            self.workspace.run("refresh", self.key, args={"repos": ["api"]})
        self.assertEqual(self.workspace.run("job", self.key)["state"], "failed")
        self.assertFalse(self.workspace.run("search_code", self.key, args={"query": "newer"})["matches"])
        self.workspace.run("refresh", self.key, args={"repos": ["api"]})
        self.assertTrue(self.workspace.run("search_code", self.key, args={"query": "newer"})["matches"])

    def test_reader_snapshot_and_parallel_selective_cli(self):
        with closing(sqlite3.connect(self.path.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA journal_mode").fetchone(), ("wal",))
            db.execute("BEGIN")

            def digests():
                return dict(db.execute("SELECT path,digest FROM files"))

            before = digests()
            self.api.write_text("x=2")
            self.batch.unlink()
            self.lib.write_text("a=3")
            argv = [
                "depvoyage",
                "refresh",
                str(self.root),
                "--home",
                str(self.home),
                "--repo",
                "api",
                "--repo",
                "batch",
                "--parallel",
                "2",
            ]
            with patch.object(sys, "argv", argv), redirect_stdout(StringIO()):
                engine.main()
            self.assertEqual(digests(), before)
            db.rollback()
            after = digests()
            self.assertNotEqual(after["api/service.py"], before["api/service.py"])
            self.assertNotIn("batch/send.py", after)
            self.assertEqual(after["api/library/a.py"], before["api/library/a.py"])
            self.workspace.run("refresh", self.key)
            self.assertNotEqual(digests()["api/library/a.py"], before["api/library/a.py"])

    def test_deployment_refresh_scopes_include_previous_namespace(self):
        try:
            import yaml
        except ImportError:
            self.skipTest("Requires optional YAML parser")
        self.assertTrue(yaml)
        service = """apiVersion: v1
kind: Service
metadata: {name: billing}
spec: {selector: {app: bill}}
"""
        deployment = """apiVersion: apps/v1
kind: Deployment
metadata: {name: processor}
spec:
  template:
    metadata: {labels: {app: bill}}
"""
        for repo in ("api", "batch"):
            folder = self.root / repo / "k8s"
            folder.mkdir()
            (folder / "service.yaml").write_text(service)
            (folder / "deployment.yaml").write_text(deployment)
        self.workspace.run("refresh", self.key)
        query = "SELECT * FROM edges WHERE rel='selects_workload' ORDER BY path"
        path = self.root / "api/k8s/service.yaml"
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(len(list(db.execute(query))), 2)
            for value in (
                service.replace("name: billing", "name: billing, namespace: another"),
                service,
                None,
            ):
                if value:
                    path.write_text(value)
                else:
                    path.unlink()
                with patch.object(
                    engine.deployment, "resolve_scope", wraps=engine.deployment.resolve_scope
                ) as resolve:
                    self.workspace.run("refresh", self.key, args={"repos": ["api"]})
                touched = {c.args[1] for c in resolve.call_args_list}
                self.assertIn("k8s:api/default", touched)
                self.assertNotIn("k8s:batch/default", touched)
                with closing(sqlite3.connect(":memory:")) as fresh:
                    engine.index(fresh, self.root)
                    self.assertEqual(list(db.execute(query)), list(fresh.execute(query)))

    def test_refresh_deletion_invalidates_remote_join_only(self):
        with closing(sqlite3.connect(self.path)) as db:
            query = "SELECT path,src,rel,dst,line FROM edges ORDER BY 1,2,3,4,5"
            self.assertTrue(any(r[2] == "http_client" for r in db.execute(query)))
            self.api.unlink()
            with patch.object(engine.grpc_links, "resolve", side_effect=AssertionError):
                self.workspace.run("refresh", self.key, args={"repos": ["api"]})
            self.assertFalse(any(r[2] == "http_client" for r in db.execute(query)))
            self.api.write_text('@app.get("/orders")\ndef replacement(): pass')
            self.workspace.run("refresh", self.key, args={"repos": ["api"]})
            with closing(sqlite3.connect(":memory:")) as fresh:
                engine.index(fresh, self.root, code=True)
                for table in ("files", "edges", "bindings", "words", "regions", "excerpts", "flows"):
                    self.assertCountEqual(
                        list(db.execute(f"SELECT * FROM {table}")),
                        list(fresh.execute(f"SELECT * FROM {table}")),
                        table,
                    )

    def test_independent_writers_and_duplicate_rejection(self):
        other = web.Workspace(self.home, demo=False)
        entered, release = threading.Event(), threading.Event()
        original = staging.prepare_file

        def pause(root, *args):
            if root == self.root:
                entered.set()
                release.wait(10)
            return original(root, *args)

        with patch.object(staging, "prepare_file", pause):
            job = self.workspace.run("start", self.key)
            try:
                self.assertTrue(entered.wait(5))
                for action in ("refresh", "start", "remove"):
                    with self.assertRaises(jobs.Busy):
                        other.run(action, self.key)
                with self.assertRaises(jobs.Busy):
                    other.add(self.root, {})
                with closing(sqlite3.connect(self.path, timeout=0)) as db:
                    db.execute("BEGIN IMMEDIATE")
                    db.rollback()
                another = self.root.parent / "second"
                another.mkdir()
                (another / "a.py").write_text("pass")
                key = other.add(another, {})["key"]
                other.run("refresh", key)
                self.assertIn(key, self.workspace.run("summary", self.key)["repos"])
                self.assertEqual(other.run("job", self.key)["id"], job["id"])
            finally:
                release.set()
                state = self.wait()
        self.assertEqual(state["state"], "completed")

    def test_cancel_after_write_rolls_back_and_allows_retry(self):
        original = engine.store_parsed
        entered, release = threading.Event(), threading.Event()

        def pause(*args):
            original(*args)
            entered.set()
            release.wait(10)

        before = self.workspace.run("summary", self.key)["status"]["native"]["last_completed_refresh"]
        self.api.write_text("def changed(): pass")
        with patch.object(engine, "store_parsed", pause):
            job = self.workspace.run("start", self.key, args={"repos": ["api"]})
            try:
                self.assertTrue(entered.wait(5))
                self.assertTrue(
                    self.workspace.run("search_code", self.key, args={"query": "orders"})["matches"]
                )
                with self.assertRaises(ValueError):
                    self.workspace.run("cancel", self.key, "wrong id")
                web.Workspace(self.home, demo=False).run("cancel", self.key, job["id"])
            finally:
                release.set()
                state = self.wait()
        self.assertEqual(state["state"], "cancelled")
        self.assertEqual(
            before, self.workspace.run("summary", self.key)["status"]["native"]["last_completed_refresh"]
        )
        self.assertFalse(self.workspace.run("search_code", self.key, args={"query": "changed"})["matches"])
        self.workspace.run("refresh", self.key)
        self.assertTrue(self.workspace.run("search_code", self.key, args={"query": "changed"})["matches"])

    def test_selective_sources_keep_workspace_relative_paths(self):
        checkout = self.root / "k8s"
        (checkout / ".git").mkdir(parents=True)
        manifest = checkout / "orders.yaml"
        manifest.write_text("kind: Service")
        self.workspace.run("refresh", self.key)
        manifest.write_text("kind: Deployment")
        self.workspace.run("refresh", self.key, args={"repos": ["k8s"]})
        self.assertEqual(self.workspace.workspace_details(self.key)["repositories"]["k8s"]["files"], 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertTrue(db.execute("SELECT 1 FROM files WHERE path='k8s/orders.yaml'").fetchone())

    def test_validate_selection_and_errors(self):
        for args in ({"repos": ["../"]}, {"repos": ["api", "other"]}, {"parallel": 0}, {"parallel": 17}):
            with self.assertRaises(ValueError):
                self.workspace.run("refresh", self.key, args=args)
        (self.root / "api/new/.git").mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, "layout changed"):
            self.workspace.run("refresh", self.key, args={"repos": ["api"]})
        self.workspace.run("refresh", self.key)
        self.assertIn("api/new", self.workspace.workspace_details(self.key)["repositories"])
