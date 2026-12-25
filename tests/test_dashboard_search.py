import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import dashboard_search, engine
from tests.test_service_links import installed


class DashboardSearchTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text, encoding="utf-8")
        return file

    def search(self, query, **options):
        return dashboard_search.find(self.db, query, **options)

    def test_occurrences_scope_masks_and_pagination(self):
        self.write("orders/api.py", "# Ship ship shipment\n" + "# ship\n" * 25)
        self.write("orders/tests/test_api.py", "# ship\n")
        self.write("orders/[helper].py", "# ship\n")
        self.write("orders-other/api.py", "# ship\n")
        engine.index(self.db, self.root, code=True)
        options = {"folder": "orders/", "masks": "*.py,!?helper].py,!orders/tests/*", "whole_words": True}
        first = self.search("ship", **options)
        self.assertEqual([f["path"] for f in first["files"]], ["orders/api.py"])
        hits = first["files"][0]["matches"]
        self.assertEqual(len(hits), 25)
        self.assertEqual(hits[0]["count"], 2)
        self.assertEqual(hits[0]["lines"][0]["spans"], [[2, 6], [7, 11]])
        self.assertEqual(first["after"], ["orders/api.py", 25])
        second = self.search("ship", **options, after=first["after"])
        self.assertEqual([h["line"] for h in second["files"][0]["matches"]], [26])
        self.assertIsNone(second["after"])
        self.assertEqual(self.search("ship", masks="[helper].py")["files"][0]["path"], "orders/[helper].py")
        self.assertEqual(self.search("Ship", match_case=True)["files"][0]["matches"][0]["count"], 1)
        self.assertEqual(self.search("shipment", whole_words=True)["files"][0]["matches"][0]["count"], 1)

    def test_ranked_and_literal_facets(self):
        for i in range(27):
            self.write(f"orders/api{i}.py", "def ship(): pass")
        self.write("orders/tests/test_api.py", "def test_ship(): ship()")
        self.write("other/api.py", "def ship(): pass")
        engine.index(self.db, self.root, code=True)
        filters = dict(scope="orders",language="Python",service="orders")
        self.assertEqual(len(self.search("ship",filters=filters)["files"]),25)
        page = dashboard_search.ranked(self.db, "ship", filters, masks="!test*")
        self.assertEqual(page["after"],25)
        other = dashboard_search.ranked(self.db, "ship", filters, masks="!test*", offset=25)
        self.assertEqual(len(other["matches"]),2)
        self.assertTrue(all(row["path"].startswith("orders/api") for row in page["matches"]+other["matches"]))
        self.assertFalse(dashboard_search.ranked(self.db,"ship",dict(filters,owner="nobody"))["matches"])

    def test_multiline_retained_source_and_clipping(self):
        file = self.write("app.py", "# filler\n" * 15 + "# before\n# after\n# " + "😀" * 420 + "end\n")
        self.write("package.json", '{\n  "password": "synthetic-test-value"\n}\n')
        engine.index(self.db, self.root, code=True)
        file.unlink()
        hit = self.search("# before\n# after")["files"][0]["matches"][0]
        self.assertEqual(hit["line"], 16)
        self.assertEqual([row["spans"] for row in hit["lines"] if row["spans"]], [[[0, 8]], [[0, 7]]])
        clipped = self.search("end")["files"][0]["matches"][0]
        self.assertTrue(clipped["clipped"])
        row = next(row for row in clipped["lines"] if row["line"] == 18)
        self.assertEqual(row["text"][80:83], "end")
        self.assertEqual(row["spans"], [[80, 83]])
        self.assertEqual(self.search("synthetic-test-value")["files"], [])
        self.assertEqual(self.search("[redacted]")["files"][0]["path"], "package.json")
        self.assertEqual(self.search("app.py")["files"], [])

    def test_source_required_and_invalid_filters(self):
        self.write("app.py", "# ship\n")
        engine.index(self.db, self.root)
        with self.assertRaisesRegex(ValueError, "Source search disabled"):
            self.search("ship")
        engine.index(self.db, self.root, code=True)
        for options in (
            {"folder": "../orders"},
            {"folder": "/"},
            {"masks": "!"},
            {"after": ["app.py", False]},
        ):
            with self.subTest(options=options), self.assertRaises(ValueError):
                self.search("ship", **options)

    @unittest.skipUnless(installed("re2"), "Install the regex extra")
    def test_re2_anchors_multiline_and_zero_width(self):
        self.write("app.py", "# before\n# after\n# After\n")
        engine.index(self.db, self.root, code=True)
        hits = self.search(r"^# before\n# after$", regex=True)["files"][0]["matches"]
        self.assertEqual(hits[0]["line"], 1)
        hits = self.search(r"^# after$", regex=True)["files"][0]["matches"]
        self.assertEqual([h["line"] for h in hits], [2, 3])
        hits = self.search("^", regex=True)["files"][0]["matches"]
        self.assertEqual(hits[0]["lines"][0]["spans"], [[0, 0]])
        with self.assertRaisesRegex(ValueError, "Invalid or unsupported RE2"):
            self.search("(?<=abc)def", regex=True)
