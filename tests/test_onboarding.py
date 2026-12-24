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
