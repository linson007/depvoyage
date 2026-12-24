import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, git_sources


class GitIndex(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.repo = self.root / "order service"
        self.repo.mkdir()
        self.git("init", "-q")
        self.file = self.repo / "publish.py"
        self.file.write_text('broker.publish({}, topic="order.cancelled")')
        (self.repo / "guide.md").write_text("https://example.org/guide")
        self.commit()

    def git(self, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(self.repo),
                "-c",
                "user.name=Test",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                *args,
            ]
        )

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "snapshot")

    def refresh(self):
        return engine.index(self.db, self.root, git_mode=True)

    def assert_clean_build(self):
        fresh = sqlite3.connect(":memory:")
        self.addCleanup(fresh.close)
        engine.index(fresh, self.root, git_mode=True)
        for table in ("words", "edges", "excerpts", "files", "revisions"):
            sql = f"SELECT * FROM {table}"
            self.assertCountEqual(self.db.execute(sql).fetchall(), fresh.execute(sql).fetchall())

    def test_deployment_selection_and_filters(self):
        self.git("clone", "--quiet", "--no-local", ".", str(self.root / "shipping"))
        self.refresh()
        pin = self.git("rev-parse", "HEAD").decode().strip()
        options = dict(git_mode=True, pins=["shipping=" + pin], checkouts=["shipping"])
        engine.index(self.db, self.root, **options)
        self.assertEqual(list(self.db.execute("SELECT prefix FROM revisions")), [("shipping/",)])
        self.assertEqual(
            list(self.db.execute("SELECT path FROM files ORDER BY path")),
            [("shipping/guide.md",), ("shipping/publish.py",)],
        )
        with self.assertRaises(ValueError):
            engine.index(self.db, self.root, exclude=["shipping"], **options)
        self.assertEqual(self.db.execute("SELECT count(*) FROM files").fetchone()[0], 2)

    def test_batched_patch_paths(self):
        (self.repo / "guide.md").write_text("first\nsecond")
        self.file.write_text("one\ntwo\nthree")
        self.commit()
        with patch.object(git_sources, "git", wraps=git_sources.git) as calls:
            self.refresh()
            self.assertEqual(sum("--unified=0" in c.args for c in calls.call_args_list), 1)
        self.assertEqual(list(self.db.execute("SELECT * FROM changes_at_head ORDER BY path"))[0][-2:], (1, 2))
        self.assertEqual(list(self.db.execute("SELECT * FROM changes_at_head ORDER BY path"))[1][-2:], (1, 3))

    def test_snapshot_and_delta(self):
        self.assertEqual(self.refresh()["reindexed"], 2)
        self.file.write_text('broker.publish({}, topic="shipment.created")')
        self.git("add", "publish.py")
        with patch.object(git_sources, "blobs", side_effect=AssertionError):
            self.assertEqual(self.refresh()["reindexed"], 0)
        self.assertTrue(engine.query(self.db, "cancel")["matches"])
        self.commit()
        reads = []
        original = git_sources.blobs

        def counted(repo, entries):
            for path, data in original(repo, entries):
                reads.append(path)
                yield path, data

        with patch.object(git_sources, "blobs", counted):
            self.assertEqual(self.refresh()["reindexed"], 1)
        self.assertEqual(reads, ["publish.py"])
        self.assertFalse(engine.query(self.db, "cancel")["matches"])
        self.file.rename(self.repo / "new name.py")
        (self.repo / "guide.md").unlink()
        (self.repo / "bad.py").write_text("def (")
        (self.repo / "link.py").symlink_to("new name.py")
        self.commit()
        result = self.refresh()
        self.assertEqual((result["removed"], result["reindexed"]), (2, 2))
        self.assertEqual(len(result["errors"]), 1)
        self.assert_clean_build()

    def test_multiple_repos_and_mode_switch(self):
        other = self.root / "shipping"
        subprocess.check_call(["git", "clone", "-q", str(self.repo), str(other)])
        self.assertEqual(self.refresh()["reindexed"], 4)
        shutil.rmtree(other)
        self.assertEqual(self.refresh()["removed"], 2)
        self.assert_clean_build()
        engine.index(self.db, self.repo, git_mode=True)
        self.assertEqual(
            self.db.execute("SELECT src FROM edges WHERE rel='publishes'").fetchone()[0], "python:publish.py"
        )
        self.file.unlink()
        engine.index(self.db, self.repo)
        self.assertFalse(engine.query(self.db, "cancel")["matches"])
        self.refresh()
        self.assert_clean_build()

    def test_rollback_and_missing_base(self):
        self.refresh()
        self.file.write_text("pass")
        self.commit()
        with patch.object(engine, "store_file", side_effect=OSError), self.assertRaises(OSError):
            self.refresh()
        self.assertTrue(engine.query(self.db, "cancel")["matches"])
        self.assertEqual(self.refresh()["reindexed"], 1)
        self.db.execute("UPDATE revisions SET head=?", ("a" * 40,))
        self.db.commit()
        self.file.unlink()
        self.commit()
        self.assertEqual(self.refresh()["removed"], 1)
        self.assert_clean_build()

    def test_partial_head_failure_preserves_snapshot(self):
        other = self.root / "shipping"
        subprocess.check_call(["git", "clone", "-q", str(self.repo), str(other)])
        self.refresh()
        saved = dict(self.db.execute("SELECT prefix,head FROM revisions"))
        stamp = self.db.execute("SELECT value FROM metadata WHERE key='refreshed_at'").fetchone()
        self.file.write_text("pass")
        self.commit()
        original = git_sources.revision

        def fail_one(repo):
            if repo == other:
                raise OSError("checkout unavailable")
            return original(repo)

        with patch.object(git_sources, "revision", fail_one), self.assertRaises(OSError):
            self.refresh()
        self.assertEqual(saved, dict(self.db.execute("SELECT prefix,head FROM revisions")))
        self.assertEqual(
            stamp, self.db.execute("SELECT value FROM metadata WHERE key='refreshed_at'").fetchone()
        )
        self.assertEqual(self.refresh()["reindexed"], 1)
        self.assert_clean_build()
