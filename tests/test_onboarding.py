"""Exercise managed project commands with private, disposable indexes."""

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stderr, redirect_stdout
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

    def managed(self, *args):
        argv = ["depvoyage", *args, "--home", str(self.home)]
        with patch.object(sys, "argv", argv), redirect_stdout(io.StringIO()) as out:
            engine.main()
            return out.getvalue()

    def test_workspace_selection_isolates_refresh_watch_and_reads(self):
        other = self.root.parent / "other"
        for root in (self.root, other):
            (root / "api/.git").mkdir(parents=True)
            (root / "api/main.py").touch()
            self.managed("init", str(root), "--yes", "--all-folders")
        catalog = web.Workspace(self.home, demo=False)
        key = next(k for k, path in catalog.repos.items() if path == str(other))
        self.assertIn(f"{key}  {other}", self.managed("workspaces", "list"))
        for root in (self.root, other):
            (root / "api/new.py").touch()
            (root / "loose.py").touch()
        with patch.object(onboarding, "sleep", side_effect=[None, KeyboardInterrupt]):
            output = self.managed("refresh", "--workspace", "other", "--repo", "api", "--watch")
        self.assertIn(f"Refreshing {other} (api)", output)
        self.assertEqual(json.loads(self.managed("index_status", "--workspace", key))["files"], 2)
        self.assertEqual(json.loads(self.managed("index_status", "--workspace", str(self.root)))["files"], 2)
        self.assertIn("Files 3", self.managed("refresh", "--workspace", key))
        self.assertEqual(json.loads(self.managed("index_status", "--workspace", self.root.name))["files"], 2)
        config = json.loads(self.managed("connect", "--print", "--workspace", "other"))
        self.assertIn(str(self.home / (key + ".sqlite")), config["mcpServers"]["depvoyage"]["args"])
        with patch.object(web, "start") as start:
            self.managed("web", "--workspace", "other")
            self.assertEqual(start.call_args.args[1], key)

    def test_workspace_ambiguity_and_conflicting_targets(self):
        self.cli("init", "--yes")
        other = self.root.parent / "nested" / self.root.name
        other.mkdir(parents=True)
        self.managed("init", str(other), "--yes")
        for args, expected in (
            (["refresh", "--workspace", self.root.name], "Ambiguous workspace"),
            (["init", "--workspace", "missing", "--yes"], "Unknown workspace"),
            (["refresh", str(other), "--workspace", str(self.root)], "either a project root"),
            (["--db", "other.sqlite", "serve", "--workspace", str(other)], "either --workspace"),
        ):
            with redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                self.managed(*args)
            self.assertIn(expected, err.getvalue())

    def test_saved_workspace_inside_git_checkout(self):
        (self.root.parent / ".git").mkdir()
        self.cli("init", "--yes", "--client", "claude")
        with patch.object(Path, "cwd", return_value=self.root):
            self.assertIn("Files 1", self.managed("doctor"))
            self.assertIn(f"Refreshing {self.root} (full workspace)", self.managed("refresh"))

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
        with patch("depvoyage.onboarding.sleep", side_effect=[None, KeyboardInterrupt]):
            self.assertIn("Refreshed", self.cli("refresh", "--watch"))
        workspace = web.Workspace(self.home, demo=False)
        (key,) = workspace.repos
        summary = workspace.run("summary", key)
        self.assertEqual(summary["mcp"], config["mcpServers"]["depvoyage"])
        self.assertEqual(summary["status"]["native"]["files"], 1)
        with closing(sqlite3.connect(":memory:")) as fresh:
            engine.index(fresh, self.root, code=True)
            self.assertEqual(summary["suggestions"], onboarding.suggestions(fresh))

    def test_dashboard_workspace_checkouts(self):
        for name in ("api", "batch", "consumer", "ignored"):
            (self.root / name / ".git").mkdir(parents=True)
            (self.root / name / "main.py").write_text("pass")
        (self.root / "docs").mkdir()
        (self.root / "docs/example.py").write_text("pass")
        self.cli("init", "--yes", "--exclude", "ignored")
        workspace = web.Workspace(self.home, demo=False)
        (key,) = workspace.repos

        def details():
            return workspace.run("summary", key, args={"workspaces": True})["workspaces"][key]

        self.assertTrue(details()["indexed"])
        self.assertEqual(
            details()["repositories"],
            {name: {"files": 1, "errors": 0} for name in ("api", "batch", "consumer")},
        )
        with closing(sqlite3.connect(self.home / (key + ".sqlite"))) as db:
            db.execute("DELETE FROM metadata WHERE key='checkout_stats'")
            db.commit()
        self.assertIsNone(details()["repositories"])
        (self.root / ".git").mkdir()
        (self.root / "api/lib").mkdir()
        (self.root / "api/lib/.git").write_text("gitdir: ../worktrees/lib")
        (self.root / "api/lib/broken.py").write_text("def invalid(")
        workspace.run("refresh", key)
        repos = details()["repositories"]
        self.assertEqual(repos["."], {"files": 2, "errors": 0})
        self.assertEqual(repos["api"], {"files": 1, "errors": 0})
        self.assertEqual(repos["api/lib"], {"files": 1, "errors": 1})
        self.assertNotIn("ignored", repos)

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
                ["Indexing repository api [1/2]", "Indexing repository apps/ui [2/2]"]
                if result == output
                else ["Indexing repository api", "Indexing repository apps/ui"],
            )

    def test_interactive_assistants_and_repeat_init(self):
        (self.root / ".git").mkdir()
        with (
            patch.object(sys.stdin, "isatty", return_value=True),
            patch.object(onboarding, "detected", side_effect=lambda name: name == "cursor"),
            patch("builtins.input", side_effect=["1,2", ""]) as prompt,
        ):
            output = self.cli("init")
            self.assertIn("1. [ ] Cursor", output)
            self.assertIn("entire indexed workspace", output)
            self.assertIn("Workspace summary", output)
            self.assertIn("Repositories 1", output)
            self.assertIn("DepVoyage is ready", output)
            self.assertIn("depvoyage connect", output)
            for client in ("claude", "cursor"):
                self.assertTrue((self.root / onboarding.CLIENTS[client]).is_file())
            self.assertFalse((self.root / ".codex/config.toml").exists())
            self.assertIn("Configured", self.cli("init"))
            self.assertEqual(prompt.call_count, 2)

    def test_interactive_skip_decline_and_manual(self):
        self.cli("init", "--yes")
        with patch.object(sys.stdin, "isatty", return_value=True):
            with patch("builtins.input", return_value="s"):
                self.cli("connect")
            with patch("builtins.input", side_effect=["1,2", "n"]):
                self.assertIn("Skipped assistant setup", self.cli("connect"))
            with patch("builtins.input", return_value="4"):
                self.assertIn('"mcpServers"', self.cli("connect"))
        self.assertFalse(any((self.root / path).exists() for path in onboarding.CLIENTS.values()))

    def test_multi_client_flags_and_status(self):
        self.cli("init", "--yes", "--client", "claude", "--client", "cursor")
        with patch.object(onboarding, "probe", side_effect=AssertionError):
            self.assertEqual(self.cli("connect", "--status").count("Configured  ("), 2)
        self.cli("connect", "codex", "cursor", "codex")
        self.assertEqual(self.cli("connect", "--status").count("Configured  ("), 3)

    def test_client_conflict_prevents_partial_setup(self):
        self.cli("init", "--yes")
        path = self.root / ".mcp.json"
        content = '{"mcpServers":{"depvoyage":{"command":"existing"}}}'
        path.write_text(content)
        self.assertIn("Conflict", self.cli("connect", "--status"))
        for names in (("cursor", "claude"), ("cursor", "--status"), ("unknown",)):
            with self.assertRaises(SystemExit), patch("sys.stderr", io.StringIO()):
                self.cli("connect", *names)
        self.assertFalse((self.root / ".cursor").exists())
        self.assertEqual(path.read_text(), content)

    def test_nested_progress_and_exclusions(self):
        (self.root / ".git").mkdir()
        for name in ("nested", "excluded"):
            (self.root / name / ".git").mkdir(parents=True)
            (self.root / name / "a.py").write_text("pass")
        (self.root / "z").mkdir()
        (self.root / "z/b.py").write_text("pass")
        output = self.cli("init", "--exclude", "excluded", "--yes")
        self.assertIn("Processed repository nested [2/2] · 1 file", output)
        self.assertIn("Processed repository my shop [1/2] · 2 files", output)
        self.assertIn("100% of repositories complete", output)
        self.assertIn("Repositories 2 · Files 3", output)
        self.assertNotIn("repository excluded", output)
        self.assertNotIn("\033", output)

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
        with patch("depvoyage.onboarding.sleep", side_effect=[None, KeyboardInterrupt]):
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
