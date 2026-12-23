"""Offline checks for public benchmark scoring and synthetic Astronomy Shop traces."""

import json
import sqlite3
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.benchmark_incidents import build, resource
from benchmarks.benchmark_public import score
from depvoyage import engine, graph, incidents


class PublicBenchmarkTests(unittest.TestCase):
    def test_exact_target_and_call_site(self):
        with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            root = Path(tmp)
            (root / "shop").mkdir()
            (root / "shop" / "api.py").write_text("from .billing import charge\ndef order():\n    charge()\n")
            (root / "shop" / "billing.py").write_text("def charge():\n    pass\n")
            engine.index(db, root)

            def recovered(line=3, target="shop/billing.py", name="charge"):
                return score(db, ("local", "shop/api.py", line, target, 1, name))["recovered"]

            self.assertTrue(recovered())
            self.assertFalse(recovered(line=2))
            self.assertFalse(recovered(target="shop/other.py"))
            self.assertFalse(recovered(name="refund"))

    def test_contract_requires_the_same_operation(self):
        with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
            engine.index(db, Path(tmp))
            probe = ("service", "client.ts", 3, "Server.java", 8, "charge")
            db.executemany(
                "INSERT INTO edges VALUES(?,?,?,?,?)",
                [
                    ("client.ts", "client", "ts_http", "http:POST /charge", 3),
                    ("api.yml", "http:POST /charge", "defines_operation", "op:charge", 2),
                    ("Server.java", "op:other", "implemented_by", "java:Server.java.Server.charge", 7),
                ],
            )
            self.assertFalse(score(db, probe)["recovered"])
            db.execute("UPDATE edges SET src='op:charge' WHERE rel='implemented_by'")
            self.assertTrue(score(db, probe)["recovered"])

    def test_checkout_payment_traces(self):
        # Synthetic OTLP. The demo's paymentFailure branch sets error.type to Error.
        # A generic error should not be interpreted as a specific mechanism.
        for error, variant, expected in [
            ("Error", "normal", "inconclusive"),
            ("DeadlineExceeded", "normal", "likely"),
            (None, "healthy", "no_observed_failure"),
        ]:
            with (
                self.subTest(error=error),
                TemporaryDirectory() as tmp,
                closing(sqlite3.connect(":memory:")) as db,
            ):
                trace = "a" * 32
                export = build(trace, "payment", None, error, None, variant)
                export["resourceSpans"][0]["resource"] = resource("checkout")
                root = Path(tmp)
                (root / "checkout.incident.jsonl").write_text(
                    "".join(json.dumps(r) + "\n" for r in incidents.convert(export, "test"))
                )
                self.assertFalse(engine.index(db, root)["errors"])
                reply = graph.run(db, "diagnose_incident", trace=trace, environment="test")
                analysis = reply["analysis"]
                self.assertEqual(analysis["status"], expected)
                if expected == "likely":
                    self.assertEqual(reply["evidence"][analysis["primary_site"]]["service"], "payment")
                    self.assertIn("timeout", [f["cause"] for f in analysis["findings"]])
                else:
                    self.assertIsNone(analysis["primary_site"])
