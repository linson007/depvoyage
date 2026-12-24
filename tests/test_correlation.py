import json
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine, graph, incidents
from tests.support import BASE, TRACE, export

URL = "https://wms.example/release"
CODE = 'def release():\n    requests.post("https://wms.example/release", timeout=float(os.getenv("WMS_TIMEOUT")))\n'


class Correlation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.repo = self.root / "warehouse"
        self.repo.mkdir()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.git("init", "-q")
        self.code = self.repo / "app.py"
        self.code.write_text(CODE)
        self.settings = self.repo / "application.properties"
        self.settings.write_text("WMS_TIMEOUT=30\nPASSWORD=private\n")
        self.commit()
        self.before = self.git("rev-parse", "HEAD").strip()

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
            ],
            text=True,
        )

    def commit(self):
        self.git("add", "-A")
        self.git("commit", "-qm", "test")

    def snapshot(self, revision):
        payload = dict(
            BASE,
            service="warehouse",
            url=URL,
            http_status=504,
            revision=revision,
            frame={"file": "warehouse/app.py", "line": 2},
        )
        data = json.dumps(payload).encode()

        def load():
            engine.store_file(self.db, engine.INCIDENTS, data, "fixture")

        return engine.index(self.db, self.root, True, runtime_update=load)

    def finding(self):
        return graph.run(self.db, "diagnose_incident", trace=TRACE, environment="prod")["analysis"][
            "findings"
        ][0]

    def test_revision_and_scope(self):
        self.snapshot(self.before)
        self.settings.write_text("WMS_TIMEOUT=1\nPASSWORD=private\n")
        self.commit()
        after = self.git("rev-parse", "HEAD").strip()
        self.assertEqual(self.snapshot(after)["reindexed"], 1)
        result = self.finding()
        self.assertEqual([r["kind"] for r in result["sources"]], ["frame", "http_call", "timeout_setting"])
        setting = result["sources"][-1]
        self.assertEqual(
            (setting["value"], setting["changed_from"], setting["deployment"]),
            ("duration:1", self.before, "match"),
        )
        self.assertEqual(
            graph.get_evidence(self.db, setting["path"], setting["line"], setting["digest"])[
                "untrusted_excerpt"
            ],
            "WMS_TIMEOUT=1",
        )
        self.assertIn("changed timeout", result["next_check"])
        self.assertNotIn("private", str(result))
        report = graph.run(self.db, "explain_root_cause", trace=TRACE, environment="prod")
        self.assertEqual(report["branches"][0]["configuration_leads"], [setting])
        self.assertEqual(self.snapshot(self.before)["reindexed"], 0)
        report = graph.run(self.db, "explain_root_cause", trace=TRACE, environment="prod")
        self.assertFalse(report["branches"][0]["configuration_leads"])
        self.assertEqual(report["branches"][0]["hops"][0]["skip"], "revision_mismatch")
        self.assertNotIn("changed_from", str(self.finding()))
        self.assertIn("mismatch", str(self.finding()))
        graph.restrict(self.db, ["@incidents"])
        self.assertEqual(self.finding()["sources"], [])

    def test_dynamic_lookalike_and_refresh(self):
        self.snapshot(self.before)
        self.assertTrue(any(x["kind"] == "timeout_setting" for x in self.finding()["sources"]))
        self.code.write_text(
            CODE.replace('"WMS_TIMEOUT"', "key")
            + CODE.replace("requests.post", "mock.post").replace("release()", "fake()")
        )
        self.commit()
        head = self.git("rev-parse", "HEAD").strip()
        self.snapshot(head)
        self.assertNotIn("timeout_setting", str(self.finding()))
        self.assertIn("changed_from", str(self.finding()))
        self.settings.rename(self.repo / "unused")
        self.commit()
        self.snapshot(self.git("rev-parse", "HEAD").strip())
        self.assertNotIn("changed_from", str(self.finding()))
        self.assertEqual(self.db.execute("select count(*) from changes_at_head").fetchone()[0], 0)
        self.assertFalse(self.db.execute("select 1 from edges where rel='timeout_value'").fetchone())

    def test_stack_frames(self):
        payload = export(100)
        resource = payload["resourceSpans"][0]
        resource["resource"]["attributes"].append(
            dict(key="service.version", value=dict(stringValue=self.before))
        )
        span = resource["scopeSpans"][0]["spans"][0]
        span.update(
            spanId="1" * 16,
            traceId=TRACE,
            events=[
                dict(
                    name="exception",
                    attributes=[
                        dict(
                            key="exception.stacktrace",
                            value=dict(
                                stringValue='File "/private/secret.py", line 5\n File "warehouse/app.py", line 2'
                            ),
                        )
                    ],
                )
            ],
        )
        row = next(incidents.convert(payload, "prod"))
        self.assertEqual(row["frame"], {"file": "warehouse/app.py", "line": 2})
        self.assertEqual(row["revision"], self.before)
        self.assertNotIn("secret", str(row))
        with self.assertRaises(ValueError):
            incidents.normalize(dict(row, frame=dict(file="../private.py", line=1)))
