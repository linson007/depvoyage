"""Changed facts are useful for impact, but can point to untouched lines."""

import io
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from depvoyage import behavior, engine, grading, review
from tests.test_hub import commit
from tests.test_service_links import installed


class ChangedLines(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "source"
        self.repo = self.root / "shop"
        self.repo.mkdir(parents=True)
        self.base = self.home / "base.sqlite"
        self.head = self.home / "head.sqlite"

    def save(self, output, stamp):
        commit(self.repo, 1700000000 + stamp)
        with closing(sqlite3.connect(output)) as db:
            self.assertFalse(engine.index(db, self.root, True)["errors"])

    def execute(self, *options):
        command = [
            "review",
            str(self.base),
            str(self.head),
            "--checkouts",
            str(self.root),
            "--changed-lines-only",
            *options,
        ]
        out = io.StringIO()
        with patch.object(sys, "argv", command), redirect_stdout(out):
            review.main()
        return json.loads(out.getvalue())

    def test_deleted_and_replaced_lines_across_several_commits(self):
        deleted = self.repo / "old [one].py"
        deleted.write_text('@app.get("/read")\ndef read(): pass\n')
        api = self.repo / "api.py"
        api.write_text('@app.get("/list")\ndef items(): pass\n')
        self.save(self.base, 0)
        deleted.unlink()
        commit(self.repo, 1700000001)
        api.write_text('# typing\n@app.post("/save")\ndef save(): pass\n')
        self.save(self.head, 2)
        api.write_text("local uncommitted change\n")
        result = self.execute()
        self.assertEqual(len(result["candidates"]), 2)
        self.assertEqual(result["line_scope"], dict(eligible=[0, 1], unchanged=[], unavailable=[]))
        with closing(review.reader(self.base)) as base, closing(review.reader(self.head)) as head:
            row = result["candidates"][0]
            corrupt = dict(row, base_digest="b" * 64)
            self.assertEqual(behavior.line_scope(base, head, self.root, [corrupt])["unavailable"], [0])

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_java"), "Java")
    def test_indirect_mapping_change_stays_advisory(self):
        path = self.repo / "Api.java"
        old = """@RequestMapping("/v1")
        class Api {
            @GetMapping("/find") void read() {}
            @PostMapping("/save") void save() {}
        }
        """
        path.write_text(old)
        self.save(self.base, 0)
        path.write_text(old.replace("/v1", "/v2").replace("/save", "/update"))
        self.save(self.head, 1)
        policy = self.home / "rules.json"
        rules = {"removed_route": {"minimum": 0.8}}
        policy.write_text(json.dumps(dict(endpoint="unused", draft_model="a", grader_model="b", rules=rules)))
        with patch.object(
            grading,
            "complete",
            side_effect=[
                ({"comment": "Verify the updated route."}, {}),
                ({"verdict": "verified", "score": 0.95}, {}),
            ],
        ) as model:
            response = self.execute("--grader", str(policy))
        self.assertEqual(model.call_count, 2)
        self.assertEqual(list(model.call_args_list[0].args[3])[0], "intent")
        self.assertEqual([r["line"] for r in response["verified"]], [4])
        self.assertEqual(len(response["candidates"]), 2)
        self.assertEqual(len(response["line_scope"]["unchanged"]), 1)
        policy.write_text(
            json.dumps(
                dict(
                    rules=rules,
                    grades=[dict(candidate=c, verdict="verified", score=1) for c in response["candidates"]],
                )
            )
        )
        self.assertEqual(self.execute("--policy", str(policy))["verified"], response["verified"])
