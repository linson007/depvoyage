"""Single-project Java test discovery with and without optional parsing."""

import json
import sqlite3
import unittest
from importlib.util import find_spec
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, graph
from depvoyage.test_selection import is_test, stem


class SpringTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, path, body):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body)

    def files(self, status="tests", **options):
        return graph.run(self.db, "list_files", status=status, **options)

    def test_names_and_helpers(self):
        for name in (
            "OrderServiceTest",
            "OrderServiceTests",
            "OrderServiceIT",
            "OrderServiceITCase",
            "TestOrderService",
            "OrderServiceIntegrationTest",
            "OrderServiceUnitTests",
            "ITOrderService",
        ):
            path = "src/integrationTest/java/shop/" + name + ".java"
            self.assertTrue(is_test(path), path)
            self.assertEqual(stem(path), "orderservice", name)
        for name in (
            "TestConfig",
            "TestDataFactory",
            "TestDataBuilder",
            "TestUtils",
            "OrdersFixture",
            "AUDIT",
        ):
            self.assertFalse(is_test(f"src/test/java/shop/{name}.java"))
        self.assertFalse(is_test("src/main/java/shop/TestAccount.java"))

    def test_filters_and_visible_counts(self):
        for name in ("OrderServiceTest", "OrderServiceIT", "TestConfig", "Fixture"):
            self.write(f"src/test/java/shop/{name}.java", f"class {name} {{}}")
        self.write("src/main/java/it/shop/OrderService.java", "class OrderService {}")
        self.write("private/SecretTest.java", "class SecretTest {}")
        engine.index(self.db, self.root)
        graph.restrict(self.db, ["src"])
        result = self.files(limit=1)
        self.assertEqual((result["total"], result["next_offset"]), (2, 1))
        self.assertNotEqual(result["files"], self.files(limit=1, offset=1)["files"])
        self.assertEqual(self.files(query="IT", folder="src/test")["total"], 1)
        self.assertEqual(self.files("test_support")["total"], 2)
        self.assertTrue(all(f["test_support"] for f in self.files("test_support")["files"]))
        self.assertEqual(graph.run(self.db, "workspace_report")["counts"]["tests"], 2)
        result = graph.run(self.db, "impact_summary", path="src/main/java/it/shop/OrderService.java")
        self.assertEqual(
            {t["path"] for t in result["tests"]["candidates"]},
            {"src/test/java/shop/OrderServiceTest.java", "src/test/java/shop/OrderServiceIT.java"},
        )

    @unittest.skipUnless(find_spec("tree_sitter_java"), "optional Java grammar")
    def test_spring_slice_and_method_evidence(self):
        main = "src/main/java/shop/OrderController.java"
        test = "src/test/java/shop/HttpScenarios.java"
        other = "src/integrationTest/java/shop/OrderControllerIT.java"
        self.write(main, "class OrderController {}")
        self.write(
            test,
            """@WebMvcTest(controllers = {OrderController.class})
class HttpScenarios {
    @org.junit.jupiter.api.Test void saves() {}
    @ParameterizedTest void rejects(int code) {}
    @Nested class Inner { @RepeatedTest(3) void retries() {} }
}""",
        )
        self.write(other, "class OrderControllerIT {}")
        self.write("src/test/java/shop/Fixture.java", 'class Fixture { String x = "@Test"; /* @Test */ }')
        self.write(
            "elsewhere/Scenarios.java", "class Scenarios { @TestFactory Object cases(){return null;} }"
        )
        engine.index(self.db, self.root)
        self.assertEqual(
            self.db.execute("SELECT path,error FROM files WHERE error IS NOT NULL").fetchall(), []
        )
        self.assertEqual(self.files()["total"], 3)
        self.assertEqual(self.files("test_support")["total"], 1)
        entry = self.files(query="HttpScenarios")["files"][0]
        self.assertEqual(
            [(m["name"], m["line"]) for m in entry["test_methods"]],
            [("saves", 3), ("rejects", 4), ("retries", 5)],
        )
        self.assertFalse(entry["source_available"])
        tests = graph.run(self.db, "impact_summary", path=main)["tests"]["candidates"]
        self.assertEqual([t["path"] for t in tests], [test, other])
        self.assertIn("Spring test targets OrderController", tests[0]["reason"])
        self.assertIn("filename", tests[1]["reason"])
        self.assertEqual(
            sum(i["tests"] for i in graph.run(self.db, "workspace_report", section="guide")["items"]), 3
        )
        self.write(test, "class HttpScenarios {}")
        engine.index(self.db, self.root)
        self.assertEqual(self.files()["total"], 2)
        graph.restrict(self.db, ["src"])
        self.assertEqual(self.files()["total"], 1)
        self.assertNotIn("elsewhere", json.dumps(self.files()))
