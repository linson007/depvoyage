"""Exercise managed project commands with private, disposable indexes."""

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, onboarding, web


class SetupTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve() / "private"
        self.root = self.home.parent / "my shop"
        self.root.mkdir()
        self.source = self.root / "routes.py"
        self.source.write_text('@app.post("/buy")\ndef buy(): pass\n')

    def cli(self, action, *args):
        root = ["--root"] if action == "connect" else []
        argv = ["depvoyage", action, *root, str(self.root), "--home", str(self.home), *args]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
            engine.main()
            return out.getvalue()

    def test_upgrade_and_update_alias(self):
        prefix = self.root / "depvoyage"
        prefix.mkdir()
        (prefix / "uv-receipt.toml").touch()
        for action in ("upgrade", "update"):
            with (
                patch.object(sys, "argv", ["depvoyage", action]),
                patch.object(sys, "prefix", str(prefix)),
                patch.object(onboarding, "__file__", str(prefix / "lib/onboarding.py")),
                patch("shutil.which", return_value="/bin/uv"),
                patch("subprocess.check_output", return_value=str(self.root) + "\n") as directory,
                patch("subprocess.run") as run,
            ):
                engine.main()
                directory.assert_called_once_with(["/bin/uv", "--no-config", "tool", "dir"], text=True)
                run.assert_called_once_with(
                    ["/bin/uv", "--no-config", "tool", "upgrade", "depvoyage"], check=True
                )
                run.reset_mock()
                directory.return_value = str(self.home)
                with self.assertRaisesRegex(ValueError, "UV_TOOL_DIR"):
                    onboarding.upgrade()
                run.assert_not_called()

    def test_upgrade_outside_uv_tool(self):
        with patch.object(sys, "prefix", str(self.root)), patch("subprocess.run") as run:
            with self.assertRaisesRegex(ValueError, "original installer"):
                onboarding.upgrade()
            run.assert_not_called()

    def test_setup_and_incremental_refresh(self):
        first = self.cli("init", "--yes", "--client", "claude")
        self.assertIn("POST /buy", first)
        self.assertIn("Files 1", self.cli("doctor"))
        config = json.loads(self.cli("connect", "--print"))
        self.assertEqual(config, json.loads((self.root / ".mcp.json").read_text()))
        self.cli("init", "--yes", "--client", "claude")
        self.assertEqual(len(list(self.home.glob("*.sqlite"))), 1)
        self.source.write_text('@app.post("/pay")\ndef pay(): pass\n')
        self.assertIn("POST /pay", self.cli("refresh"))
        self.source.rename(self.root / "new.py")
        self.source.write_text("pass\n")
        self.assertIn("Files 2", self.cli("refresh"))
        self.source.unlink()
        with patch("depvoyage.onboarding.time.sleep", side_effect=[None, KeyboardInterrupt]):
            self.assertIn("Refreshed", self.cli("refresh", "--watch"))
        workspace = web.Workspace(self.home, demo=False)
        (key,) = workspace.repos
        summary = workspace.run("summary", key)
        self.assertEqual(summary["mcp"], config["mcpServers"]["depvoyage"])
        self.assertEqual(summary["status"]["native"]["files"], 1)
        with closing(sqlite3.connect(":memory:")) as fresh:
            engine.index(fresh, self.root, code=True)
            self.assertEqual(summary["suggestions"], onboarding.suggestions(fresh))

    def test_repository_progress(self):
        api = self.root / "api"
        ui = self.root / "apps" / "ui"
        (api / ".git").mkdir(parents=True)
        ui.mkdir(parents=True)
        (ui / ".git").write_text("gitdir: ../worktrees/ui")
        (self.root / "node_modules" / "ignored" / ".git").mkdir(parents=True)
        for repo in (api, ui):
            (repo / "main.py").write_text("pass")
        output = self.cli("init", "--yes")
        self.assertIn("Files 3", output)
        self.assertIn("Scanning repository apps/ui", output)
        for result in (output, self.cli("refresh")):
            self.assertEqual(
                [line for line in result.splitlines() if line.startswith("Indexing repository ")],
                ["Indexing repository api", "Indexing repository apps/ui"],
            )

    def indexed_paths(self):
        with closing(sqlite3.connect(next(self.home.glob("*.sqlite")))) as db:
            return {path for (path,) in db.execute("SELECT path FROM files")}

    def test_interactive_selection_and_reconfigure(self):
        (self.root / "api" / ".git").mkdir(parents=True)
        (self.root / "api" / "main.py").write_text("pass")
        (self.root / "docs").mkdir()
        (self.root / "docs" / "notes.md").write_text("# Notes")
        with patch.object(sys.stdin, "isatty", return_value=True), patch("builtins.input", return_value=""):
            output = self.cli("init", "--client", "none")
            self.assertIn("Detected Python", output)
            self.assertNotIn("Markdown", output)
            self.assertEqual(self.indexed_paths(), {"api/main.py"})
        (self.root / "other").mkdir()
        (self.root / "other" / "other.py").write_text("pass")
        self.cli("init", "--yes")
        self.assertEqual(self.indexed_paths(), {"api/main.py"})
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch("builtins.input", return_value="2,4"),
        ):
            self.cli("init", "--reconfigure", "--client", "none")
        self.assertEqual(self.indexed_paths(), {"docs/notes.md", "routes.py"})
        with patch("depvoyage.onboarding.time.sleep", side_effect=[None, KeyboardInterrupt]):
            self.cli("refresh", "--watch")
        self.assertEqual(self.indexed_paths(), {"docs/notes.md", "routes.py"})

    def test_explicit_folder_rules_and_dashboard_refresh(self):
        for name in ("api", "web"):
            (self.root / name / ".git").mkdir(parents=True)
            (self.root / name / "main.py").write_text("pass")
            (self.root / name / "docs").mkdir()
            (self.root / name / "docs" / "notes.md").write_text("# Notes")
        self.cli("init", "--yes", "--only", "api", "--only", ".")
        self.assertEqual(self.indexed_paths(), {"api/main.py", "api/docs/notes.md", "routes.py"})
        self.cli("init", "--yes", "--exclude", "docs", "--exclude", "web")
        workspace = web.Workspace(self.home, demo=False)
        workspace.run("refresh", next(iter(workspace.repos)))
        self.assertEqual(self.indexed_paths(), {"api/main.py", "routes.py"})
        self.cli("init", "--yes", "--repos-only")
        (self.root / "new" / ".git").mkdir(parents=True)
        (self.root / "new" / "new.py").write_text("pass")
        self.cli("refresh")
        self.assertIn("new/new.py", self.indexed_paths())
        self.assertNotIn("routes.py", self.indexed_paths())
        self.cli("init", "--yes", "--all-folders")
        self.assertEqual(len(self.indexed_paths()), 6)

    def test_single_repo_and_invalid_selection(self):
        (self.root / ".git").mkdir()
        (self.root / "docs").mkdir()
        (self.root / "docs" / "notes.md").write_text("# Notes")
        with patch.object(sys.stdin, "isatty", return_value=True), patch("builtins.input") as prompt:
            self.cli("init", "--client", "none")
            prompt.assert_not_called()
        with (
            self.assertRaises(SystemExit),
            redirect_stdout(io.StringIO()),
            patch("sys.stderr", io.StringIO()),
        ):
            self.cli("init", "--only", "../outside")
        self.assertEqual(self.indexed_paths(), {"routes.py", "docs/notes.md"})

    def test_empty_and_failed_parse(self):
        self.source.unlink()
        self.cli("init", "--yes")
        with self.assertRaises(SystemExit):
            self.cli("doctor")
        self.source.write_text("def broken(\n")
        self.assertIn("Parse errors 1", self.cli("refresh"))
        with self.assertRaises(SystemExit):
            self.cli("doctor")

    def test_config_protection(self):
        config = onboarding.server(self.home / "test.sqlite")
        for name in ("claude", "cursor"):
            path = self.root / onboarding.CLIENTS[name]
            path.parent.mkdir(exist_ok=True)
            path.write_text('{"mcpServers":{"other":{}},"keep":true}')
            onboarding.configure(self.root, name, config)
            saved = path.read_text()
            self.assertIn("other", json.loads(saved)["mcpServers"])
            self.assertTrue(json.loads(saved)["keep"])
            with self.assertRaises(ValueError):
                onboarding.configure(self.root, name, {"command": "other"})
            self.assertEqual(saved, path.read_text())
        path.unlink()
        path.symlink_to(self.source)
        with self.assertRaises(ValueError):
            onboarding.configure(self.root, "cursor", config)

    def test_codex(self):
        self.cli("init", "--yes")
        self.cli("connect", "codex")
        self.cli("connect", "codex")
        path = self.root / ".codex/config.toml"
        self.assertEqual(path.read_text().count("[mcp_servers.depvoyage]"), 1)
        if sys.version_info >= (3, 11):
            path.write_text('# keep this\n[mcp_servers.other]\ncommand="other"\n')
            self.cli("connect", "codex")
            self.assertTrue(path.read_text().startswith("# keep this"))
            with self.assertRaises(ValueError):
                onboarding.configure(self.root, "codex", {"command": "other"})

    def test_root_and_languages(self):
        (self.root / ".git").mkdir()
        with patch.object(Path, "cwd", return_value=self.root / "nested"):
            self.assertEqual(onboarding.root_for(None), self.root)
        with patch("importlib.util.find_spec", return_value=None):
            self.assertEqual(
                list(onboarding.missing({"JavaScript", "Python", "Go", "YAML"})), ["Go", "JavaScript", "YAML"]
            )

    def test_doctor_does_not_run_or_replace_client_commands(self):
        self.cli("init", "--yes", "--client", "cursor")
        self.assertIn("cursor project entry matches", self.cli("doctor"))
        path = self.root / ".cursor/mcp.json"
        original = '{"mcpServers":{"depvoyage":{"command":"unrelated"}}}'
        path.write_text(original)
        with self.assertRaises(SystemExit):
            self.cli("doctor")
        self.assertEqual(path.read_text(), original)
        self.assertFalse((self.root / ".codex").exists())

    def test_project_web(self):
        self.cli("init", "--yes")
        with patch.object(web, "start") as start:
            self.cli("web", "--no-browser")
            args, key = start.call_args.args
            self.assertTrue(args.no_browser)
            self.assertIn(key, json.loads((self.home / "repos.json").read_text()))
