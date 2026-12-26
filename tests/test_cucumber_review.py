"""Synthetic checks for pinned step hints. The PR gate must remain conservative."""

import hashlib
import io
import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from depvoyage import cucumber, engine, pr_report


class Patterns(unittest.TestCase):
    def test_parameters_and_optional_suffix(self):
        for pattern, text in [
            ("Undo {string}th operation", 'Undo "3"th operation'),
            ("Balance {double} {word}", "Balance -2.40 EUR"),
        ]:
            with self.subTest(pattern=pattern, text=text):
                parts = cucumber.expression(pattern)
                self.assertIsNotNone(parts)
                self.assertTrue(cucumber.matches(parts, text))
                self.assertFalse(cucumber.matches(parts, text + " extra"))

    def test_unsupported_and_wrong_types(self):
        for value in ("^(.*)$", "hello {custom}", "A {}", "A/B", "hello {int}{word}", "nested (a(b))"):
            self.assertIsNone(cucumber.expression(value))
        for pattern, text in [("A {int}", "A 1.2"), ("A {string}", "A plain"), ("A {word}", "A two words")]:
            self.assertFalse(cucumber.matches(cucumber.expression(pattern), text))

    def test_gherkin_boundaries(self):
        self.assertEqual(
            list(
                cucumber.steps('''Feature: Account
Given Description
Background:
  Given balance
  """
  Then doc string
  """
Scenario Outline: details
  When transfer <qty>
  | Then ignored |
Examples:
Then ignored
''')
            ),
            [(4, "balance"), (9, "transfer <qty>")],
        )


@unittest.skipUnless(find_spec("tree_sitter_java"), "Requires Java parser")
class CucumberReview(unittest.TestCase):
    def test_literal_imports_and_unrelated_annotations(self):
        java = b"""import io.cucumber.java.en.*;
class Glue {
    // @Given("comment")
    @Given("one") void a() {}
    @other.Then("two") void b() {}
    @io.cucumber.java.en.And("three") void c() {}
    @Given(DYNAMIC) void d() {}
}"""
        self.assertEqual(list(cucumber.definitions(java)), [(4, ["one"]), (6, ["three"]), (7, None)])
        self.assertEqual(list(cucumber.definitions(b"import other.Given; " + java)), [(6, ["three"])])

    def test_optional_ending(self):
        java = (
            b'import io.cucumber.java.en.*; class Glue { @And("Account has {int} item(s)") void count() {} }'
        )
        patterns = list(cucumber.definitions(java))
        for step in ("Account has 1 item", "Account has 2 items"):
            self.assertEqual(sum(cucumber.matches(p, step) for _, p in patterns), 1)

    def test_local_annotation_shadows_wildcard(self):
        java = b'import io.cucumber.java.en.*; @interface Then {} class Glue { @Then("ok") void f() {} }'
        self.assertEqual(list(cucumber.definitions(java)), [])

    def test_ambiguity_on_one_line_and_empty_features(self):
        java = 'import io.cucumber.java.en.*; class Glue { @Given("ok") void a() {} @When("ok") void b() {} }'
        with tempfile.TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            (Path(tmp) / "Glue.java").write_text(java)
            engine.index(db, Path(tmp), code=True)
            inputs = [
                ("a.feature", b"Feature: Sample\nScenario: Ready\n Given ok"),
                ("b.feature", b"Feature: Empty\n"),
            ]
            result = cucumber.scan(db, inputs, "")
            self.assertEqual(result["counts"], {"ambiguous": 1})
            self.assertEqual(result["files"][1]["status"], "no_recognized_steps")
            with patch.object(cucumber, "MAX_STEPS", 0), self.assertRaises(ValueError):
                cucumber.scan(db, inputs, "")

    def test_pinned_comparison(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            repo = root / "repo"
            repo.mkdir()

            def git(*args):
                return subprocess.check_output(
                    [
                        "git",
                        "-C",
                        str(repo),
                        "-c",
                        "user.name=test",
                        "-c",
                        "user.email=test@example.org",
                        "-c",
                        "commit.gpgsign=false",
                        *args,
                    ]
                )

            git("init", "-q")

            def save(filename, code=True):
                git("add", "-A")
                git("commit", "--allow-empty", "-qm", "fixture")
                dest = root / filename
                with closing(sqlite3.connect(dest)) as db:
                    engine.index(db, repo, git_mode=True, code=code)
                return str(dest)

            f = repo / "private.feature"
            f.write_text("Feature: Demo\nScenario: old\n Given old\n")
            java = repo / "Glue.java"
            java.write_text('import io.cucumber.java.en.Given; class Glue { @Given("old") void first() {} }')
            base = save("base.db")
            f.unlink()
            new = repo / "new.feature"
            new.write_text(
                'Feature: Demo\nScenario: new\n Given new "hidden"\n And overlap\n When no match\n Then <outline>\n'
            )
            java.write_text("""import io.cucumber.java.en.*;
class Glue {
  @When("new {string}") void first() {}
  @Given("overlap") void second() {}
  @Then("{word}") void third() {}
  @Then("^(.*)$") void unsupported() {}
}""")
            digest = hashlib.sha256(java.read_bytes()).hexdigest()
            head = save("head.db")
            new.write_text("Feature: Dirty\nScenario: Not committed\nGiven dirty")
            java.unlink()
            dest = root / "result.json"

            def invoke(index):
                args = [
                    "depvoyage-pr",
                    base,
                    index,
                    "--graph",
                    index,
                    "--json",
                    str(dest),
                    "--cucumber-repo",
                    str(repo),
                    "--summary-only",
                    "--gate",
                ]
                with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()) as out:
                    result = pr_report.run()
                self.assertEqual(result, 2)
                self.assertNotIn("private.feature", out.getvalue())
                return json.loads(dest.read_text())

            result = invoke(head)
            self.assertIn("unreviewed_paths", result["incomplete"])
            hints = result["cucumber"]
            self.assertEqual(hints["base"]["files"][0]["path"], "private.feature")
            self.assertEqual(
                hints["head"]["counts"], dict(inferred=1, ambiguous=1, unresolved=1, unsupported=1)
            )
            rows = hints["head"]["files"][0]["steps"]
            self.assertEqual(rows[0]["definitions"], [dict(path="Glue.java", line=3, digest=digest)])
            self.assertEqual(len(rows[1]["definitions"]), 2)
            self.assertEqual(hints["head"]["unsupported_definitions"], 1)
            self.assertNotIn("hidden", json.dumps(hints))
            self.assertNotIn("dirty", json.dumps(hints))
            with self.assertRaises(ValueError):
                invoke(save("no-source.db", code=False))
