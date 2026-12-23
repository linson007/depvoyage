import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import graph
import sync


def export(timestamp, env="prod"):
    def attr(key, value):
        return {"key": key, "value": {"stringValue": value}}

    span = {
        "startTimeUnixNano": str(timestamp * 10**9),
        "kind": 3,
        "attributes": [attr("url.full", "https://wms.example/release?token=secret")],
    }
    attrs = [attr("service.name", "warehouse")]
    if env:
        attrs.append(attr("deployment.environment.name", env))
    return {"resourceSpans": [{"resource": {"attributes": attrs}, "scopeSpans": [{"spans": [span]}]}]}


class SyncTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.repo = root / "repo"
        self.repo.mkdir()
        self.folder = root / "exports"
        self.folder.mkdir()
        self.batch = self.folder / "first.json"
        self.batch.write_text(json.dumps(export(100)))
        self.traces = sync.TraceDirectory(self.folder, "prod", 10)
        self.db = sqlite3.connect(root / "test.sqlite")
        self.addCleanup(self.db.close)
        self.git("init", "-q")
        self.source = self.repo / "worker.py"
        self.source.write_text('requests.post("https://wms.example/release")')
        self.git("add", ".")
        self.git("commit", "-qm", "start")

    def git(self, *args):
        subprocess.run(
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
            ],
            check=True,
        )

    def poll(self, now):
        return sync.refresh(self.db, self.repo, self.traces, now)

    def test_incident_ttl_and_rollback(self):
        from test_incidents import BASE, TRACE

        batch = self.folder / "sample.incident.jsonl"
        batch.write_text(json.dumps(BASE) + "\n" + json.dumps(dict(BASE, environment="dev")))
        incident_dir = sync.IncidentDirectory(self.folder, "prod", 10)

        def refresh(now):
            return sync.refresh(self.db, self.repo, self.traces, now, incident_dir=incident_dir)

        self.assertEqual(refresh(101)["incident_records"], 1)
        self.assertEqual(refresh(102)["observations"], 1)
        batch.write_text("invalid")
        with self.assertRaises(ValueError):
            refresh(103)
        self.assertEqual(graph.diagnose_incident(self.db, TRACE, "prod")["candidates"], [0])
        batch.write_text(json.dumps(BASE))
        self.assertEqual(refresh(111)["incident_records"], 0)
        with self.assertRaises(ValueError):
            graph.diagnose_incident(self.db, TRACE, "prod")
        refresh(105)
        engine.index(self.db, self.repo, git_mode=True)
        self.assertFalse(self.db.execute("SELECT 1 FROM incidents").fetchone())

    def test_merge_expire_and_scope(self):
        (self.folder / "dev.json").write_text(json.dumps(export(104, "dev")))
        (self.folder / "unknown.json").write_text(json.dumps(export(104, None)))
        self.assertEqual(self.poll(105)["observations"], 1)
        next_batch = self.folder / "second.json"
        next_batch.write_text(json.dumps(export(103)))
        self.assertEqual(self.poll(105)["reindexed"], 0)
        facts = engine.query(self.db, "warehouse")["evidence"]
        observed = next(e for e in facts if e["provenance"] == "observed")
        self.assertTrue(observed["observed_at"].endswith("01:43+00:00"))
        self.assertNotIn("commit", observed)
        self.assertNotIn("secret", str(facts))
        self.assertTrue(any("commit" in e for e in facts))
        next_batch.unlink()
        with patch.object(sync, "observations", side_effect=AssertionError):
            self.assertEqual(self.poll(107)["observations"], 1)
            self.assertEqual(self.poll(111)["observations"], 0)
        self.assertFalse(engine.query(self.db, "warehouse")["matches"])
        self.poll(105)
        graph.restrict(self.db, ["repo"])
        self.assertFalse(engine.query(self.db, "warehouse")["matches"])

    def test_invalid_batch_and_transaction_rollback(self):
        self.poll(101)
        self.source.write_text("pass")
        self.git("commit", "-qam", "remove")
        self.batch.write_text("{")
        with self.assertRaises(ValueError):
            self.poll(102)
        self.assertEqual(len(engine.query(self.db, "warehouse")["evidence"]), 2)
        self.batch.write_text(json.dumps(export(102)))
        original = engine.store_file

        def fail(db, path, *args):
            if path == engine.RUNTIME:
                raise ValueError("bad manifest")
            original(db, path, *args)

        with patch.object(engine, "store_file", side_effect=fail), self.assertRaises(ValueError):
            self.poll(103)
        self.assertEqual(len(engine.query(self.db, "warehouse")["evidence"]), 2)
        self.assertEqual(self.poll(103)["reindexed"], 1)
        self.assertEqual(len(engine.query(self.db, "warehouse")["evidence"]), 1)
        engine.index(self.db, self.repo, True)
        self.assertFalse(engine.query(self.db, "warehouse")["matches"])
