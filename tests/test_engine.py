import json
import shutil
import sqlite3
import subprocess
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine


class Discovery(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve() / "demo"
        shutil.copytree(Path(__file__).resolve().parents[1].joinpath("example"), self.root)
        self.path = self.root.parent / "db.sqlite"
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.assertEqual(engine.index(self.db, self.root)["reindexed"], 4)

    def test_traversal(self):
        result = engine.query(self.db, "partial order cancellation")
        self.assertEqual(len(result["evidence"]), 7)
        self.assertEqual(
            result["urls_without_docs_in_results"], ["url:https://carrier.example/shipments/cancel"]
        )
        self.assertIn("whole reservations", str(result))
        self.assertFalse(engine.query(self.db, "unrelated")["matches"])
        self.assertTrue(engine.query(self.db, "inventory", 1)["truncated"])

    def test_refresh(self):
        self.assertEqual(engine.index(self.db, self.root)["reindexed"], 0)
        (self.root / "shipping/carrier.py").unlink()
        file = self.root / "fulfilment/warehouse.py"
        file.write_text("requests.post(config.url)")
        result = engine.index(self.db, self.root)
        self.assertEqual(result, {"reindexed": 1, "removed": 1, "errors": []})
        self.assertNotIn("consumes", str(engine.query(self.db, "cancel")))
        self.assertIn("unresolved:", str(engine.query(self.db, "warehouse")))
        file.write_text("def (")
        self.assertTrue(engine.index(self.db, self.root)["errors"])
        self.assertFalse(engine.query(self.db, "warehouse")["matches"])

    def test_stdio_without_checkouts(self):
        shutil.rmtree(self.root)
        messages = [
            {
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "test", "version": "1"},
                },
            },
            {"method": "notifications/initialized"},
            {"id": 2, "method": "tools/list"},
            {
                "id": 3,
                "method": "tools/call",
                "params": {"name": "analyze_impact", "arguments": {"intent": "inventory", "depth": 99}},
            },
            {
                "id": 4,
                "method": "tools/call",
                "params": {"name": "analyze_impact", "arguments": {"intent": "inventory"}},
            },
        ]
        data = "".join(json.dumps(dict(m, jsonrpc="2.0")) + "\n" for m in messages)
        output = subprocess.check_output(
            [sys.executable, "-m", "depvoyage", "--db", str(self.path), "serve"],
            text=True,
            input=data,
            timeout=5,
        )
        init, listing, error, response = map(json.loads, output.splitlines())
        self.assertIn("tools", init["result"]["capabilities"])
        self.assertEqual(listing["result"]["tools"][0]["name"], "analyze_impact")
        self.assertTrue(error["result"]["isError"])
        self.assertIn("order.cancelled", response["result"]["content"][0]["text"])
