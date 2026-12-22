import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import engine
import graph
import semantic

AVAILABLE = all(importlib.util.find_spec(name) for name in ("numpy", "onnxruntime", "tokenizers")) and all(
    (semantic.DIRECTORY / Path(name).name).is_file() for name in semantic.FILES
)


class Semantics(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        for folder, capability in [("sales", "order cancellation"), ("inventory", "warehouse stock count")]:
            (self.root / folder).mkdir()
            (self.root / folder / "facts.depvoyage.jsonl").write_text(
                '{"source":"capability:'
                + capability
                + '","relation":"implements","target":"system:'
                + folder
                + '"}'
            )

    def discover(self, intent):
        return graph.run(self.db, "discover", intent=intent)["matches"]

    def test_no_implicit_download(self):
        with patch.object(semantic, "urlopen", side_effect=AssertionError):
            engine.index(self.db, self.root)
            with self.assertRaises(ValueError):
                self.discover("order cancellation")

    @unittest.skipUnless(AVAILABLE, "Install semantic dependencies and weights")
    def test_paraphrase_restriction_and_refresh(self):
        engine.index(self.db, self.root, embeddings=True)
        intent = "stop my shopping transaction"
        self.assertFalse(engine.query(self.db, intent)["matches"])
        match = self.discover(intent)[0]
        self.assertEqual(match["node"], "capability:order cancellation")
        self.assertIn(
            "order cancellation",
            graph.get_evidence(self.db, match["path"], match["line"], match["digest"])["untrusted_excerpt"],
        )
        with patch.object(semantic, "encode", side_effect=AssertionError):
            engine.index(self.db, self.root, embeddings=True)
        graph.restrict(self.db, ["inventory"])
        self.assertNotIn("sales", str(self.discover(intent)))
        self.assertEqual(self.discover("physiology of a whale"), [])

    @unittest.skipUnless(AVAILABLE, "Install semantic dependencies and weights")
    def test_deletions(self):
        engine.index(self.db, self.root, embeddings=True)
        (self.root / "sales/facts.depvoyage.jsonl").unlink()
        engine.index(self.db, self.root, embeddings=True)
        self.assertNotIn("sales", str(self.discover("order cancellation")))
        engine.index(self.db, self.root)
        with self.assertRaises(ValueError):
            self.discover("warehouse")
