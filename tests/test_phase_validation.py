import shutil
import sqlite3
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks import benchmark_cluster, benchmark_holdout
from depvoyage import engine, java_analysis


class ValidationTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, name, body):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(body)
        return path

    def test_duplicate_names(self):
        for repo in ("shop", "other"):
            self.write(repo + "/ops.py", "def submit(): pass\n")
        self.write(
            "shop/client.py", "from .ops import submit\ndef call(): submit()\ndef shadow(submit): submit()\n"
        )
        engine.index(self.db, self.root)
        seed = "shop/client.py"
        self.assertEqual(benchmark_holdout.predict(self.db, seed), {"shop/ops.py"})
        labels = [
            (seed, 2, "shop/ops.py.submit", "other/ops.py.submit"),
            (seed, 3, "other/ops.py.submit", "shop/ops.py.submit"),
        ]
        result = benchmark_holdout.score(self.db, labels)
        self.assertEqual(result, {"sites": 2, "hits": 1, "misses": [seed + ":3"], "distractor_hits": []})
        labels = [(seed, 2, "other/ops.py.submit", "shop/ops.py.submit")]
        self.assertEqual(benchmark_holdout.score(self.db, labels)["distractor_hits"], [seed + ":2"])

    def test_groups_reject_cross_scope_and_overlap(self):
        a, b = "repo/a/src/main/java", "repo/b/src/main/java"
        for groups in [
            [a],
            [a + ",other/src/main/java"],
            [a + "," + a],
            [a + ",repo/../src/main/java"],
            [a + "," + b, b + ",repo/c/src/main/java"],
        ]:
            with self.assertRaises(ValueError):
                java_analysis.source_groups(groups)

    @unittest.skipUnless(
        find_spec("tree_sitter_java") and find_spec("tree_sitter") and shutil.which("javac"),
        "Requires JDK and Java grammar",
    )
    def test_group_resolution_and_invalidation(self):
        a, b = "repo/api/src/main/java", "repo/core/src/main/java"
        self.write(a + "/Api.java", "package api; class Api { void run() { core.Work.start(); } }")
        dep = self.write(
            b + "/Work.java", "package core; public class Work { public static void start() {} }"
        )
        self.write("repo/core/src/test/java/Work.java", dep.read_text())
        group = [a + "," + b]

        def refresh(groups):
            result = engine.index(self.db, self.root, java_modules=True, java_groups=groups)
            self.assertFalse(result["errors"])
            return result["reindexed"], self.db.execute(
                "SELECT dst FROM edges WHERE rel='java_calls' AND src=?", ("java:" + a + "/Api.java.Api.run",)
            ).fetchall()

        self.assertEqual(refresh([]), (3, []))
        expected = [("java:" + b + "/Work.java.Work.start",)]
        self.assertEqual(refresh(group), (3, expected))
        self.assertEqual(refresh([b + "," + a]), (0, expected))
        dep.unlink()
        self.assertEqual(refresh(group), (1, []))

    def test_pods_are_local_and_unprivileged(self):
        for role in ("payment", "checkout"):
            spec = benchmark_cluster.pod(role, "local:test", "fail")["spec"]
            self.assertFalse(spec["automountServiceAccountToken"])
            container = spec["containers"][0]
            self.assertEqual(container["imagePullPolicy"], "Never")
            self.assertFalse(container["securityContext"]["allowPrivilegeEscalation"])
            self.assertEqual("readinessProbe" in container, role == "payment")
