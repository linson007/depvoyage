"""Use disposable repositories to check CI behavior without publishing."""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from scripts import release
from scripts.check_changes import check
from scripts.check_docs import check_tool_inputs

ROOT = Path(__file__).resolve().parents[1]


class AutomationTests(unittest.TestCase):
    def test_documented_tool_inputs(self):
        tools = [{"name": "lookup", "inputSchema": {"properties": {"path": {}, "offset": {}}}}]
        row = "| `lookup` | path, optional offset | Results |"
        self.assertEqual(list(check_tool_inputs(row, tools)), [])
        stale = "| `lookup` | paths, optional offset | Result path |"
        self.assertEqual(list(check_tool_inputs(stale, tools)), ["README inputs missing for lookup: ['path']"])
        self.assertEqual(list(check_tool_inputs("", tools)), ["README tool differences: ['lookup']"])

    def test_new_series_starts_at_zero(self):
        self.assertEqual(release.version(1), release.SERIES + ".0")
        self.assertEqual(release.version(2), release.SERIES + ".1")

    def test_review(self):
        with self.assertRaises(SystemExit):
            check(["depvoyage/web.js", "tests/test_graph.py"])
        check(["depvoyage/engine.py", "architecture/SYSTEM.md"])
        check(["depvoyage/engine.py"], "Refactor only, identical output")
        check(["tests/test_graph.py", "site/app.js"])
        for path in ("MANIFEST.in", "requirements/regex.txt", "requirements/ci.lock"):
            with self.subTest(path=path):
                with self.assertRaises(SystemExit):
                    check([path])
                check([path, "CONTRIBUTING.md"])

    def test_versions_and_review_in_git(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)

            def run(*args, ok=True):
                result = subprocess.run(
                    args,
                    cwd=root,
                    check=False,
                    text=True,
                    capture_output=True,
                    env={k: v for k, v in os.environ.items() if not k.startswith("GIT_")},
                )
                self.assertEqual(result.returncode == 0, ok, result.stderr)
                return result.stdout.strip()

            def commit(message):
                run("git", "add", ".")
                run("git", "-c", "user.name=CI", "-c", "user.email=ci@example.org", "commit", "-m", message)
                return run("git", "rev-parse", "HEAD")

            run("git", "init", "-q")
            init = root / "depvoyage/__init__.py"
            chart = root / "deploy/helm/depvoyage/Chart.yaml"
            for path in (init, chart):
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text((ROOT / path.relative_to(root)).read_text())
            anchor = commit("Start")
            script = root / "release.py"
            script.write_text((ROOT / "scripts/release.py").read_text().replace(release.ANCHOR, anchor))
            cli = (sys.executable, str(script))
            review = (sys.executable, str(ROOT / "scripts/check_changes.py"))
            self.assertEqual(run(*cli, "--next"), release.version(1))
            (root / "depvoyage/web.js").write_text("change")
            first = commit("New behavior")
            run(*review, "--base", anchor, ok=False)
            self.assertEqual(run(*cli, "--next"), release.version(2))
            run("git", "add", ".")
            run(*review)
            self.assertIn(release.version(2), init.read_text())
            self.assertIn(release.version(2), chart.read_text())
            (root / "depvoyage/web.js").write_text("refactor")
            second = commit("Internal change\n\nDocs-impact: No visible change")
            run(*review, "--base", first)
            run(*cli, "--tag", "v" + release.version(2), ok=False)
            run("git", "update-ref", "refs/remotes/origin/main", second)
            run(*cli, "--tag", "v" + release.version(1), ok=False)
            run(*cli, "--tag", "v" + release.version(2))
            commits = [first, second]
            self.assertEqual(
                [r["tag"] for r in release.plan(commits, release.ANCHOR)],
                ["v" + release.version(1), "v" + release.version(2)],
            )
            self.assertEqual([r["sha"] for r in release.plan(commits, first)], [second])
            with self.assertRaises(SystemExit):
                release.plan(commits, "other")
