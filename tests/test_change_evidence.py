"""Milestone regressions using disposable workspaces and replica publications."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from tests.test_hub import commit
from depvoyage import engine, graph, pr_report, publish_index, web


class ChangeEvidence(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.base = Path(directory.name).resolve()
        self.root = self.base / "shop"
        self.root.mkdir()
        web.sample(self.root)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_removal_survives_refresh(self):
        workspace = web.Workspace(self.base / "private", demo=False)
        key = workspace.add(self.root, {})["key"]
        path = "orders/api.py"

        def draft():
            return workspace.run("change_review", key, args={"paths": [path]})

        initial = draft()
        self.assertEqual(initial["report"]["impact"]["totals"]["services"], 2)
        original = (self.root / path).read_text()
        (self.root / path).write_text(original.split("    await")[0] + "    pass\n")
        workspace.run("refresh", key)
        workspace.run("refresh", key)
        after = draft()
        self.assertIn("removed_contract", after["report"]["gaps"])
        self.assertEqual(after["report"]["impact"]["groups"], [])
        (item,) = after["report"]["removed_contracts"]
        self.assertEqual(item["target"], "topic:order.cancelled")
        self.assertEqual(item["digest"], initial["report"]["snapshot"]["files"][0]["digest"])
        self.assertEqual({e["service"] for e in item["callers"]}, {"shipping", "warehouse"})
        self.assertIn("shipping/listener.py:1", after["markdown"])
        with closing(sqlite3.connect(workspace.home / (key + ".sqlite"))) as db:
            self.assertIn("removed_contracts", graph.run(db, "impact_summary", paths=[path]))
            graph.restrict(db, ["orders"])
            self.assertNotIn("shipping", json.dumps(graph.run(db, "impact_summary", paths=[path])))
        (self.root / path).write_text(original)
        workspace.run("refresh", key)
        self.assertFalse(draft()["report"]["removed_contracts"])

    def test_deleted_route_and_scope_reset(self):
        path = "orders/status.py"
        (self.root / path).write_text('@app.get("/status")\ndef status(): pass\n')
        (self.root / "shipping/check.py").write_text('requests.get("http://orders/status")\n')
        workspace = web.Workspace(self.base / "private", demo=False)
        key = workspace.add(self.root, {})["key"]

        def draft():
            return workspace.run("change_review", key, args={"paths": [path]})["report"]

        (self.root / path).write_text("def broken(")
        workspace.run("refresh", key)
        self.assertFalse(draft()["removed_contracts"])
        (self.root / path).write_text('@app.get("/status")\ndef renamed(): pass\n')
        workspace.run("refresh", key)
        self.assertFalse(draft()["removed_contracts"])
        (self.root / path).unlink()
        workspace.run("refresh", key)
        (item,) = draft()["removed_contracts"]
        self.assertEqual(item["callers"][0]["path"], "shipping/check.py")
        workspace.add(self.root, {"only": ["orders"]})
        self.assertFalse(draft()["removed_contracts"])

    def test_team_citations_follow_each_file(self):
        folder = self.root / "shipping"
        (folder / "CODEOWNERS").write_text("listener.py @one\nother.py @two\n")
        for name in ("other", "unowned"):
            (folder / (name + ".py")).write_text((folder / "listener.py").read_text())
        engine.index(self.db, self.root)
        result = graph.run(self.db, "impact_summary", paths=["orders/api.py"], group_by="team")
        groups = {g["team"]: g for g in result["groups"]}
        for owner, file in [("team:one", "listener"), ("team:two", "other"), ("(no owner found)", "unowned")]:
            self.assertEqual(groups[owner]["files"], 1)
            self.assertEqual(groups[owner]["evidence"][0]["path"], "shipping/" + file + ".py")

    def test_test_only_changes_do_not_seed_package_consumers(self):
        (self.root / "orders/package.json").write_text('{"name":"demo"}')
        (self.root / "shipping/package.json").write_text('{"dependencies":{"demo":"1.0"}}')
        for name in ("test_math", "math_test", "math"):
            (self.root / f"orders/{name}.py").write_text("def test_math(): pass\n")
        engine.index(self.db, self.root)
        for name in ("test_math", "math_test", "math"):
            path = f"orders/{name}.py"
            result = graph.run(self.db, "impact_summary", path=path)
            expected = name == "math"
            self.assertEqual(bool(result["groups"]), expected)
            self.assertEqual(bool(pr_report.contracts(self.db, [path])[0]), expected)

    def test_old_remote_multi_page_is_unverified(self):
        engine.index(self.db, self.root)
        self.db.execute("DELETE FROM metadata WHERE key='generation'")

        def run(**kw):
            return graph.run(self.db, "impact_summary", **dict(kw, limit=1))

        run.remote = True
        _, notes, *_ = pr_report.dependents(run, ["topic:order.cancelled"], set())
        self.assertIn("unverified_snapshot", notes)

    def test_same_oldest_shard_different_replica(self):
        shards = []
        for name in ("orders", "shipping"):
            shard = self.base / (name + ".sqlite")
            folder = self.base / name
            folder.mkdir()
            (self.root / name).rename(folder / name)
            commit(folder / name, 1700000000)
            with closing(sqlite3.connect(shard)) as db:
                engine.index(db, folder, git_mode=True)
            shards.append(shard)
        output = self.base / "graph.sqlite"
        publish_index.publish(output, shards, strict=True)
        with closing(publish_index.reader(output)) as db:
            first = graph.run(db, "impact_summary", node="topic:order.cancelled")
        (folder / "shipping/listener.py").write_text("pass")
        commit(folder / "shipping", 1700000010)
        with closing(sqlite3.connect(shards[1])) as db:
            engine.index(db, folder, git_mode=True)
        publish_index.publish(output, shards, strict=True)
        with closing(publish_index.reader(output)) as db:
            second = graph.run(db, "impact_summary", node="topic:order.cancelled")
        self.assertEqual(first["analysis"]["indexed_at"], second["analysis"]["indexed_at"])
        self.assertNotEqual(first["totals"]["services"], second["totals"]["services"])

        def run(offset, **kw):
            return second if offset else dict(first, next_offset=1)

        run.remote = True
        with self.assertRaisesRegex(ValueError, "snapshot changed"):
            pr_report.dependents(run, ["topic:order.cancelled"], set())
