"""CI output stays count-only, even when detailed artifacts are requested."""

import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout, redirect_stderr
from pathlib import Path
from unittest.mock import patch
from xml.etree import ElementTree as ET

from depvoyage import ci_report, engine, pr_report


class CIReport(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.src = self.root / "src"
        self.src.mkdir()
        self.base = self.index("old")
        (self.src / "private-name.py").write_text("def invalid(\n")
        self.head = self.index("new")

    def index(self, name):
        file = self.root / (name + ".sqlite")
        with closing(sqlite3.connect(file)) as db:
            engine.index(db, self.src)
        return str(file)

    def run_cli(self, *args):
        stdout = io.StringIO()
        argv = ["depvoyage-pr", self.base, self.head, "--graph", self.base, *map(str, args)]
        with (
            patch.object(sys, "argv", argv),
            redirect_stdout(stdout),
            patch.object(pr_report, "post", side_effect=AssertionError),
        ):
            result = pr_report.main()
        return result, stdout.getvalue()

    def test_ci_artifacts(self):
        step = self.root / "step.md"
        step.write_text("Previous step\n")
        junit = self.root / "report.xml"
        details = self.root / "private.json"
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY=str(step)):
            code, text = self.run_cli(
                "--job-summary", "--summary-only", "--gate", "--junit", junit, "--json", details
            )
        self.assertEqual(code, 2)
        self.assertTrue(step.read_text().startswith("Previous step\n"))
        self.assertIn(text, step.read_text())
        self.assertNotIn("private-name", text + junit.read_text())
        self.assertIn("private-name.py", json.loads(details.read_text())["changed_parse_errors"])
        root = ET.parse(junit).getroot()
        self.assertEqual(root.get("tests"), "4")
        self.assertEqual(len(root.findall("./testcase/failure")), int(root.get("failures")))
        self.assertGreater(int(root.get("failures")), 0)
        self.assertEqual(self.run_cli("--summary-only")[0], 0)
        self.assertEqual(self.run_cli("--junit", junit), (0, text))
        self.assertIn(pr_report.MARKER, self.run_cli()[1])

    def test_private_error(self):
        stderr = io.StringIO()
        with redirect_stderr(stderr), patch.object(pr_report, "reader", side_effect=OSError("private-name")):
            self.assertEqual(self.run_cli("--summary-only"), (2, ""))
        self.assertNotIn("private-name", stderr.getvalue())
        self.assertIn("OSError", stderr.getvalue())

    def test_gate_conditions(self):
        report = dict(incomplete=[], changed_parse_errors=[], graph_parse_errors=0, unowned=[])
        self.assertFalse(ci_report.held(report))
        self.assertEqual(ET.fromstring(ci_report.junit(report)).get("failures"), "0")
        for name in report:
            self.assertTrue(
                ci_report.held({**report, name: 1 if name == "graph_parse_errors" else ["private"]})
            )

    def test_selected_checks_drive_all_gate_outputs(self):
        junit = self.root / "selected.xml"
        details = self.root / "selected.json"
        code, text = self.run_cli(
            "--summary-only",
            "--gate",
            "--gate-on",
            "owners",
            "--gate-on",
            "owners",
            "--junit",
            junit,
            "--json",
            details,
        )
        self.assertEqual(code, 0)
        self.assertIn("Outside the selected gate", text)
        self.assertEqual(ET.fromstring(junit.read_text()).get("tests"), "1")
        self.assertEqual(json.loads(details.read_text())["gate_checks"], ["owners"])
        self.assertEqual(self.run_cli("--summary-only", "--gate", "--gate-on", "changes")[0], 2)
        self.assertNotIn("private-name", text)
        for name, field in (("compiler", "compiler_gaps"), ("unresolved", "unresolved_calls")):
            report = json.loads(details.read_text())
            report[field] = 1
            report["gate_checks"] = [name]
            self.assertTrue(ci_report.held(report))
            self.assertEqual(ET.fromstring(ci_report.junit(report)).get("failures"), "1")
        with self.assertRaises(SystemExit), redirect_stderr(io.StringIO()):
            self.run_cli("--gate-on", "changes")

    def test_output_validation(self):
        alias = self.root / "link.xml"
        os.link(self.base, alias)
        with patch.dict(os.environ, GITHUB_STEP_SUMMARY=""), redirect_stderr(io.StringIO()):
            for args in [
                ("--job-summary",),
                ("--junit", self.base),
                ("--junit", self.head),
                ("--junit", alias),
                ("--junit", self.head + "-wal"),
                ("--summary-only", "--post", "example/shop#1"),
                ("--junit", "same", "--output", "same"),
            ]:
                with self.assertRaises(SystemExit):
                    self.run_cli(*args)
