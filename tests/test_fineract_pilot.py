"""Synthetic regressions for gaps found during the public Fineract pilot."""

import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

from benchmarks import benchmark_fineract
from depvoyage import ci_report, engine, extractors, git_sources, graph, pr_report, review
from tests.test_team_workflow import request


@unittest.skipUnless(find_spec("tree_sitter_java"), "optional Java parser")
class RestResources(unittest.TestCase):
    def routes(self, source):
        return [
            (dst, line)
            for _, rel, dst, line in extractors.extract("api/Resource.java", source)
            if rel == "handles"
        ]

    def test_resource(self):
        for package in ("jakarta.ws.rs", "javax.ws.rs"):
            src = (
                f"import {package}.Path; import {package}.GET; import {package}.POST;\n"
                + """
@Path("v1/items/") class Resource {
  @GET @Path("/{id}") public void get() {}
  @POST public void add() {}
  @Path("sub") public void sub() {}
}
"""
            )
            self.assertEqual(self.routes(src), [("route:GET /v1/items/{id}", 4), ("route:POST /v1/items", 5)])
            self.assertFalse(self.routes(src.replace(package, "example.other")))

    def test_wildcard_and_shadow(self):
        src = """import javax.ws.rs.*;
@Path("orders") class Orders {
    @GET public void list() {}
    @GET @Path(DYNAMIC) public void get() {}
    class Nested { @GET public void unrelated() {} }
}"""
        self.assertEqual(
            self.routes(src),
            [("route:GET /orders", 3), ("unresolved:java:api/Resource.java.Orders.get:4", 4)],
        )
        self.assertEqual(self.routes("import app.GET; " + src), [])
        self.assertEqual(self.routes("import app.Path; " + src), [])
        self.assertEqual(self.routes(src + "\n@interface GET {}"), [])
        self.assertEqual(
            self.routes('@jakarta.ws.rs.Path("a") class A { @jakarta.ws.rs.PATCH public void update() {} }'),
            [("route:PATCH /a", 1)],
        )


class ReviewCoverage(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.repo = Path(root.name)
        self.git("init", "-q")

    def git(self, *args):
        return subprocess.check_output(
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
            ]
        )

    def snapshot(self, db=None):
        self.git("add", "-A")
        self.git("commit", "-qm", "fixture")
        if db is None:
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
        engine.index(db, self.repo, git_mode=True)
        return db

    def test_shallow_history_ignores_boundaries(self):
        path = self.repo / "app.py"
        (self.repo / "unrelated.py").write_text("pass")
        db = None
        for n in range(3):
            path.write_text(f"x = {n}")
            db = self.snapshot(db)
        with tempfile.TemporaryDirectory() as tmp:
            self.git("clone", "--quiet", "--depth=2", self.repo.as_uri(), tmp)
            git_sources.index_history(db, Path(tmp), "", "HEAD", engine.SKIP, False)
            self.assertEqual(db.execute("SELECT path FROM history").fetchall(), [("app.py",)])

    def test_covered_junit_and_scoped_inventory(self):
        path = self.repo / "example.py"
        path.write_text("v=1")
        a = self.snapshot()
        path.write_text("v=2")
        b = self.snapshot()
        result = pr_report.build(a, b, b)
        self.assertFalse(ci_report.held(result))
        self.assertIn("1 Git path changed · 1 reviewed · 0 omitted", ci_report.junit(result))
        a.rollback()
        graph.restrict(a, ["elsewhere"])
        self.assertIsNone(git_sources.path_coverage(a, b, ["example.py"]))

    def test_unsupported(self):
        path = self.repo / "private.feature"
        path.write_text("before")
        a = self.snapshot()
        path.write_text("after")
        b = self.snapshot()
        result = pr_report.build(a, b, b)
        self.assertTrue(ci_report.held(result))
        self.assertEqual(result["path_coverage"], {"git": 1, "reviewed": 0, "omitted": 1})
        self.assertIn("unreviewed_paths", result["incomplete"])
        self.assertNotIn("private.feature", str(result))

    def test_offline_replay_rejects_wrong_parent_and_wrong_diff(self):
        path = self.repo / "module.py"
        path.write_text("n=1")
        db = self.snapshot()
        before = self.git("rev-parse", "HEAD").decode().strip()
        path.write_text("n=2")
        self.snapshot(db)
        after = self.git("rev-parse", "HEAD").decode().strip()
        path.write_text("invalid working tree!")
        case = (1, before, after, 1, 0)
        (result,) = benchmark_fineract.replay(self.repo, [case])
        self.assertEqual(result["coverage"], dict(git=1, reviewed=1, omitted=0))
        with self.assertRaisesRegex(ValueError, "first parent"):
            list(benchmark_fineract.replay(self.repo, [(1, after, after, 1, 0)]))
        with self.assertRaisesRegex(ValueError, "Reference diff"):
            list(benchmark_fineract.replay(self.repo, [(1, before, after, 2, 0)]))

    def test_rename_parse_failure_and_excluded_edit(self):
        path = self.repo / "original.py"
        path.write_text("pass")
        excluded = self.repo / "node_modules" / "other.py"
        excluded.parent.mkdir()
        excluded.write_text("pass")
        base = self.snapshot()
        path.rename(self.repo / "renamed.py")
        excluded.write_text("n=1")
        (self.repo / "broken.py").write_text("def broken(")
        head = self.snapshot()
        report = pr_report.build(base, head, head)
        self.assertEqual(report["path_coverage"], dict(git=4, reviewed=2, omitted=2))
        self.assertIn("unreviewed_paths", report["incomplete"])
        self.assertTrue(report["changed_parse_errors"])
        self.assertTrue(ci_report.held(report))

    def test_mixed_and_old_inventory(self):
        path = self.repo / "private.feature"
        path.write_text("before")
        a = self.snapshot()
        path.write_text("intermediate")
        b = self.snapshot()
        path.unlink()
        (self.repo / "new.py").write_text("value=1")
        self.snapshot(b)
        result = pr_report.build(a, b, b)
        self.assertEqual(result["path_coverage"], {"git": 2, "reviewed": 1, "omitted": 1})
        for text in (pr_report.markdown(result), ci_report.summary(result), ci_report.junit(result)):
            self.assertIn("2 Git paths", text)
            self.assertIn("1 omitted", text)
            self.assertNotIn("private.feature", text)
        a.rollback()
        b.rollback()
        b.execute("DROP TABLE git_inventory")
        result = pr_report.build(a, b, b)
        self.assertIn("unverified_paths", result["incomplete"])
        self.assertIn("unverified", ci_report.summary(result))


class SearchEvidence(unittest.TestCase):
    def test_focused_retained_source(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        with tempfile.TemporaryDirectory() as tmp:
            for folder in ("open", "hidden"):
                p = Path(tmp) / folder / "app.py"
                p.parent.mkdir()
                p.write_text("# verification marker\n# " + "X" * 450 + "\n")
            engine.index(db, Path(tmp), code=True)
        graph.restrict(db, ["open"])

        def call(tool, **args):
            return engine.dispatch(db, request(1, tool, **args), review_tools=True)["result"]

        m = json.loads(
            call("search_code", query="verification marker", strategy="literal")["content"][0]["text"]
        )["matches"]
        self.assertEqual(len(m), 1)
        args = {k: m[0][k] for k in ("path", "line", "digest")}
        self.assertIn("verification marker", call("get_evidence", **args)["content"][0]["text"])
        long_hit = json.loads(call("get_evidence", **{**args, "line": 2})["content"][0]["text"])
        self.assertEqual(len(long_hit["untrusted_excerpt"]), 400)
        self.assertTrue(long_hit["truncated"])
        with self.assertRaises(ValueError):
            graph.run(db, "get_evidence", **args)
        for overrides in [
            dict(path="hidden/app.py"),
            dict(digest="bad"),
            dict(line=0),
            dict(line=9999),
            dict(retained=True),
        ]:
            self.assertTrue(call("get_evidence", **{**args, **overrides})["isError"])


class StorageAndSchema(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def connect(self):
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        return db

    def test_avro_union_and_opaque_fields(self):
        def index(fields):
            db = self.connect()
            (self.root / "order.avsc").write_text(
                json.dumps(dict(name="Order", type="record", fields=fields), indent=2)
            )
            engine.index(db, self.root)
            return db

        field = dict(
            name="extensions",
            type=["null", dict(type="map", values=dict(type="array", items="bytes"))],
            doc="unrelated",
            default=None,
        )
        after = index([field, dict(name="opaque", type={"unexpected": "unrelated"})])
        edges = list(after.execute("select rel,dst from edges"))
        self.assertIn(("declares_type", "type:null|map<array<bytes>>"), edges)
        self.assertNotIn("unrelated", str(edges))
        diff = review.compare(index([]), after)
        self.assertEqual(
            [(c["category"], c["side"]) for c in diff["candidates"]], [("added_field", "head")] * 2
        )
        self.assertEqual(diff["missing_compatibility_checks"], ["order.avsc"])
        changed = index([dict(field, type=["null", dict(type="map", values="int")])])
        self.assertEqual(
            [c["category"] for c in review.compare(index([field]), changed)["candidates"]], ["changed_type"]
        )

    @unittest.skipUnless(find_spec("tree_sitter_java"), "optional Java parser")
    def test_lookup_rollback_and_legacy_words(self):
        db = self.connect()
        db.execute("CREATE TABLE words(path TEXT,term TEXT,node TEXT,PRIMARY KEY(path,term,node))")
        (self.root / "app.py").write_text("print(1)")
        with patch.object(engine, "store_file", side_effect=ValueError("failure")):
            with self.assertRaisesRegex(ValueError, "failure"):
                engine.index(db, self.root, java=True)
        self.assertTrue(db.execute("select 1 from sqlite_master where name='lookup'").fetchone())
        engine.index(db, self.root)
        self.assertEqual(db.execute("select count(*) from files").fetchone()[0], 1)

    @unittest.skipUnless(
        shutil.which("java") and find_spec("tree_sitter_java"), "Requires JDK and Java parser"
    )
    def test_java_constant_refresh(self):
        api = self.root / "shop"
        api.mkdir()
        constants = api / "Names.java"
        constants.write_text('class Names { static final String BASE="orders"; }')
        (api / "Api.java").write_text("""import jakarta.ws.rs.*;
// Multibyte offsets 🧪
@Path("v1/"+Names.BASE) class Api {
    @GET @Path("{id}") public void get() {}
}""")
        db = self.connect()

        def routes():
            engine.index(db, self.root, java=True)
            self.assertFalse(db.execute("select 1 from edges where rel='java_path_hint'").fetchone())
            return [r[0] for r in db.execute("select dst from edges where rel='handles'")]

        self.assertEqual(routes(), ["route:GET /v1/orders/{id}"])
        constants.write_text('class Names { static final String BASE="billing"; }')
        self.assertEqual(routes(), ["route:GET /v1/billing/{id}"])
        constants.unlink()
        self.assertTrue(routes()[0].startswith("unresolved:"))
