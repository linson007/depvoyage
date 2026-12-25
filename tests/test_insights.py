"""Reviewer workflows against real indexes, commits, and scoped reads."""

import json
import sqlite3
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, graph, web


class Insights(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.root = self.base / "shop"
        self.root.mkdir()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def report(self, section, **options):
        return graph.run(self.db, "workspace_report", section=section, **options)

    def test_review_and_grants(self):
        web.sample(self.root)
        for name in ["orders/helpers.py", "shipping/internal.py"]:
            (self.root / name).write_text("def _private():\n" + "    pass\n" * 60)
        (self.root / "shipping/tests").mkdir()
        (self.root / "shipping/tests/test_internal.py").write_text(
            '@broker.subscriber("order.cancelled")\ndef test_cancel(event): pass\n'
        )
        (self.root / "orders/tests/test_api.py").write_text("def test_other(): pass\n")
        (self.root / "shipping/invalid.py").write_text("def broken(")
        engine.index(self.db, self.root, code=True)
        report = self.report("health", limit=1)
        self.assertEqual(report["next_offset"], 1)
        self.assertEqual(report["items"][0]["path"], "shipping/invalid.py")
        findings = self.report("debt", query="helpers")["items"][0]["findings"]
        self.assertEqual({f["kind"] for f in findings}, {"unreferenced", "duplicate", "complexity"})
        architecture = self.report("architecture")
        orders = architecture["items"][0]
        self.assertEqual(orders["cluster_size"], 3)
        self.assertEqual({n["name"] for n in orders["dependents"]}, {"warehouse", "shipping"})
        self.assertIn("topic:order.cancelled", self.report("guide")["markdown"])
        self.assertEqual(
            self.report("architecture", query="warehouse/")["items"][0]["dependencies"][0]["name"], "orders"
        )

        def tests():
            return graph.run(self.db, "impact_summary", paths=["orders/api.py"])["tests"]["candidates"]

        self.assertIn("shipping/tests/test_internal.py", [r["path"] for r in tests()])
        graph.restrict(self.db, ["orders"])
        for section in ("health", "debt", "changes", "architecture", "guide"):
            result = json.dumps(self.report(section))
            self.assertNotIn("shipping", result)
            self.assertNotIn("warehouse", result)
        self.assertNotIn("duplicate", json.dumps(self.report("debt")))
        self.assertEqual(self.report("architecture")["level"], "folder")
        self.assertEqual(
            [r["path"] for r in tests()], ["orders/tests/test_cancel.py", "orders/tests/test_api.py"]
        )
        self.assertIn("graph step", tests()[0]["reason"])
        self.assertIn("filename", tests()[1]["reason"])
        symbols = graph.run(self.db, "list_symbols", query="CANCEL")
        self.assertEqual(len(symbols["items"]), 2)
        node = symbols["items"][0]["candidates"][0]
        evidence = graph.run(self.db, "expand_node", node=node)["evidence"]
        self.assertIn(node, [e["target"] for e in evidence])
        self.assertIn(node, [e["source"] for e in evidence])

    def git(self, folder, *args):
        return subprocess.check_output(
            [
                "git",
                "-C",
                str(folder),
                "-c",
                "user.name=Example",
                "-c",
                "user.email=test@example.org",
                "-c",
                "commit.gpgsign=false",
                *args,
            ],
            text=True,
        ).strip()

    def test_compare_single_checkout_and_stale_review(self):
        workspace = web.Workspace(self.base / "home", demo=False)
        self.git(self.root, "init", "-q")
        (self.root / "src").mkdir()
        (self.root / "tests").mkdir()
        api = self.root / "src/api.py"
        api.write_text('@app.get("/orders")\ndef orders(): pass\n')
        test = self.root / "tests/test_api.py"
        test.write_text('def test_orders(): requests.get("https://api.example/orders")\n')
        self.git(self.root, "add", ".")
        self.git(self.root, "commit", "-qm", "first")
        self.git(self.root, "branch", "baseline")
        api.write_text("def orders(): pass\n")
        test.write_text("def test_orders(): pass\n")
        self.git(self.root, "commit", "-qam", "second")
        key = workspace.add(self.root, {})["key"]
        args = dict(repository=".", base="baseline", head="HEAD", merge="on")
        report = workspace.run("compare", key, args=args)
        for impact in report["impact"].values():
            self.assertEqual(impact["changed_services"], ["shop"])
            self.assertEqual(impact["totals"]["services"], 0)
        self.assertEqual(report["diff"]["src/api.py"]["removed"], "1")
        ref = report["base_revisions"][""]
        api.write_text("# working copy\n")
        source = workspace.run("compare_source", key, args=dict(repository=".", ref=ref, path="src/api.py", line=1))
        self.assertIn("/orders", source["untrusted_lines"][0])
        test.unlink()
        paths = ["src/api.py", "tests/test_api.py", "unknown.py"]
        draft = workspace.run("change_review", key, args={"paths": paths})
        self.assertEqual([f["state"] for f in draft["report"]["snapshot"]["files"]], ["modified", "missing"])
        self.assertIn("WARNING · modified", draft["markdown"])
        self.assertNotIn("working copy", draft["markdown"])
        test.symlink_to(api)
        snapshot = workspace.run("change_review", key, args={"paths": paths})["report"]["snapshot"]
        self.assertEqual(snapshot["files"][1]["state"], "unavailable")

    def test_selective_git_history_and_compare(self):
        workspace = web.Workspace(self.base / "home", demo=False)
        for name in ("orders", "cart"):
            repo = self.root / name
            repo.mkdir()
            self.git(repo, "init", "-q")
            (repo / "CODEOWNERS").write_text("* @shop/" + name + "\n")
            (repo / "api.py").write_text('@app.get("/' + name + '")\ndef run(): pass\n')
            (repo / "test_other.py").write_text("def test_ok(): pass\n")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-qm", "private subject")
            self.git(repo, "branch", "baseline")
            self.git(repo, "commit", "--allow-empty", "-qm", "empty")
            for path in ("api.py", "test_other.py"):
                with (repo / path).open("a") as file:
                    file.write("# " + name + "\n")
            self.git(repo, "commit", "-qam", "next")
        key = workspace.add(self.root, {"repos_only": True})["key"]

        def review(name):
            return workspace.run("file_review", key, args={"path": name + "/api.py"})

        result = review("orders")
        self.assertEqual(len(result["history"]["commits"]), 2)
        self.assertNotIn("private subject", json.dumps(result))
        self.assertEqual([i["path"] for i in result["companions"]], ["orders/test_other.py"])
        self.assertIn("2 commits", result["impact"]["tests"]["candidates"][0]["reason"])
        orders = self.root / "orders"
        (orders / "test_other.py").unlink()
        (orders / "api.py").write_text("def run(): pass\n")
        self.git(orders, "commit", "-qam", "remove endpoint")
        workspace.run("refresh", key, args={"repos": ["orders"]})
        self.assertEqual(review("orders")["companions"], [])
        self.assertEqual(len(review("orders")["history"]["commits"]), 3)
        self.assertEqual(len(review("cart")["history"]["commits"]), 2)
        args = dict(repository="orders", base="baseline", head="HEAD")
        report = workspace.run("compare", key, args=args)
        self.assertIn("removed_route", [f["category"] for f in report["candidates"]])
        self.assertEqual(report["file_status"], {"api.py": "modified", "test_other.py": "deleted"})
        self.assertEqual(report["reviewers"], ["team:shop/orders"])
        self.assertEqual(report["impact"]["base"]["tests"]["candidates"][0]["path"], "test_other.py")
        self.assertEqual(report["impact"]["head"]["tests"]["candidates"], [])
        with self.assertRaises(ValueError):
            workspace.run("compare", key, args=dict(args, repository="../cart"))
        self.assertEqual(review("orders")["companions"], [])
