"""CI artifacts, Git data and derived calls must describe the same snapshot."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, evidence, graph, java_context, publish_index, scip, scip_manifest, sync
from tests.test_hub import SECURE, commit
from tests.test_service_links import installed


CALLER = "java maven acme:shop 1 Client#run()."
TARGET = "java maven acme:orders 1 Api#buy()."
CLIENT = "class Client { void run() {\n  Api.buy();\n} }"
SERVER = "class Api { static void buy() {} }"


def document(name, sites):
    return {
        "documents": [
            {
                "relativePath": name,
                "occurrences": [
                    dict(symbol=symbol, range=[line, col, col + 3], symbolRoles=role)
                    for symbol, line, col, role in sites
                ],
            }
        ]
    }


class CompilerExports(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "workspace"
        self.output = self.home / "ci"
        self.output.mkdir()
        self.manifest = self.output / "exports.json"
        self.exports = []
        for folder, name, source, rows in (
            ("shop", "Client.java", CLIENT, [(CALLER, 0, CLIENT.index("run"), 1), (TARGET, 1, 6, 0)]),
            ("orders", "Api.java", SERVER, [(TARGET, 0, SERVER.index("buy"), 1)]),
        ):
            repo = self.root / folder
            repo.mkdir(parents=True)
            (repo / name).write_text(source)
            sha = commit(repo, 1700000000)
            (self.output / (folder + ".json")).write_text(json.dumps(document(name, rows)))
            self.exports.append((folder, sha, folder + ".json"))
        self.make()
        self.dbfile = self.home / "base.sqlite"
        self.db = sqlite3.connect(self.dbfile)
        self.addCleanup(self.db.close)

    def make(self):
        self.manifest.write_text(json.dumps(scip_manifest.bundle(self.output, self.exports)))

    def index(self, db=None):
        return engine.index(
            db or self.db, self.root, True, code=True, region_chunks=True, scip_manifest=self.manifest
        )

    def occurrences(self, db=None):
        return graph.run(db or self.db, "symbol_occurrences", symbol=TARGET)["matches"]

    def calls(self, db):
        return graph.run(db, "references", node="scip:" + TARGET, kind="callers")["evidence"]

    def test_import_reuse_expiry_and_manual_merge(self):
        self.assertEqual(self.index()["scip"], dict(imported=2, new_occurrences=3, reused=0, removed=0))
        self.assertEqual([row["role"] for row in self.occurrences()], ["definition", "reference"])
        with patch.object(scip, "decode", side_effect=AssertionError("decoded twice")):
            self.assertEqual(self.index()["scip"]["reused"], 2)
        old = evidence.token(self.db)
        self.exports.pop()
        self.make()
        self.assertEqual(self.index()["scip"]["removed"], 1)
        self.assertEqual([row["role"] for row in self.occurrences()], ["reference"])
        self.assertNotEqual(evidence.token(self.db), old)
        old = evidence.token(self.db)
        java_context.ingest(
            self.db, document("Client.java", [(TARGET, 2, 0, 0)]), "shop/", self.exports[0][1]
        )
        self.assertNotEqual(evidence.token(self.db), old)
        self.assertEqual(len(self.occurrences()), 2)
        self.assertEqual(self.index()["scip"]["imported"], 1)
        self.assertEqual(len(self.occurrences()), 1)
        self.manifest.write_text("[]")
        self.index()
        self.assertFalse(self.occurrences())
        self.assertFalse(self.calls(self.db))

    def test_failed_refresh_leaves_the_previous_revision_and_citations(self):
        self.index()
        old = evidence.token(self.db)
        old_heads = dict(self.db.execute("SELECT * FROM revisions"))
        new_sha = commit(self.root / "shop", 1700000010)
        with self.assertRaisesRegex(ValueError, "revision"):
            self.index()
        self.exports[0] = "shop", new_sha, "shop.json"
        self.make()
        (self.output / "orders.json").write_text('{"documents":[]}')
        with self.assertRaisesRegex(ValueError, "checksum"):
            self.index()
        self.make()
        with self.assertRaisesRegex(ValueError, "usable"):
            self.index()
        self.assertEqual(evidence.token(self.db), old)
        self.assertEqual(dict(self.db.execute("SELECT * FROM revisions")), old_heads)
        self.assertEqual(len(self.occurrences()), 2)
        with self.assertRaises(ValueError):
            with engine.index_target(self.home / "failed.sqlite", self.dbfile) as db:
                self.index(db)
        self.assertFalse((self.home / "failed.sqlite").exists())
        engine.index(self.db, self.root, True, code=True, region_chunks=True)
        self.assertEqual([row["role"] for row in self.occurrences()], ["definition"])

    def test_malformed_exports_and_escape(self):
        with self.assertRaisesRegex(ValueError, "Git"):
            engine.index(self.db, self.root, scip_manifest=self.manifest)
        data = json.loads(self.manifest.read_bytes())
        outside = self.home / "outside.json"
        outside.write_bytes((self.output / "shop.json").read_bytes())
        (self.output / "link.json").symlink_to(outside)
        for record in (
            [data[0], data[0]],
            [dict(data[0], artifact="../outside.json")],
            [dict(data[0], artifact="link.json")],
            [dict(data[0], artifact=str(outside))],
            [dict(data[0], prefix="orders/")],
            [dict(data[0], sha256="abcd")],
            [dict(data[0], extra=1)],
            {"entries": data},
        ):
            self.manifest.write_text(json.dumps(record))
            with self.assertRaises(ValueError):
                self.index()
        self.assertFalse(self.db.execute("SELECT 1 FROM revisions").fetchone())

    def test_cli_and_sync(self):
        command = [sys.executable, "-m", "depvoyage.scip_manifest", "--directory", str(self.output)]
        for entry in self.exports:
            command.extend(("--checkout", *entry))
        self.assertEqual(json.loads(subprocess.check_output(command)), json.loads(self.manifest.read_bytes()))
        common = ["--scip-manifest", str(self.manifest), "--code", "--region-chunks"]
        flags = ["--db", str(self.dbfile)]
        response = subprocess.check_output(
            [sys.executable, "-m", "depvoyage", *flags, "index", str(self.root), "--git", *common]
        )
        indexed = json.loads(response)
        self.assertEqual(indexed["scip"]["imported"], 2)
        self.assertEqual(bool(indexed["errors"]), not installed("tree_sitter", "tree_sitter_java"))
        refreshed = subprocess.run(
            [sys.executable, "-m", "depvoyage.sync", *flags, str(self.root), "--once", *common],
            capture_output=True,
        )
        self.assertEqual(refreshed.returncode, int(bool(indexed["errors"])), refreshed.stderr)
        status = json.loads(refreshed.stdout)
        self.assertEqual(status["errors"], indexed["errors"])
        self.assertEqual(status["scip"]["reused"], 2)
        self.assertEqual(len(self.occurrences()), 2)

    def test_root_binary_and_multiple_artifacts(self):
        export = [(".", *self.exports[0][1:])]
        if installed("google", "google.protobuf"):
            index = scip.index_type()()
            doc = index.documents.add(relative_path="Client.java")
            doc.occurrences.add(symbol=TARGET, range=[1, 6, 9])
            doc.occurrences.add(symbol="extra", range=[0, 0, 5])
            (self.output / "more.scip").write_bytes(index.SerializeToString())
            export.append((".", export[0][1], "more.scip"))
        self.manifest.write_text(json.dumps(scip_manifest.bundle(self.output, export)))
        result = sync.refresh(self.db, self.root / "shop", scip_manifest=self.manifest)
        self.assertEqual(result["scip"]["new_occurrences"], 1 + len(export))
        self.assertEqual([row["path"] for row in self.occurrences()], ["Client.java"])

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_java"), "Java")
    def test_calls_survive_publication_and_scope(self):
        self.index()
        replica = self.home / "published.sqlite"
        publish_index.publish(replica, [self.dbfile], strict=True)
        with closing(publish_index.reader(replica)) as db:
            self.assertEqual(self.calls(db), self.calls(self.db))
            self.assertEqual(self.calls(db)[0]["source"], "scip:" + CALLER)
            graph.restrict(db, ["orders"])
            self.assertFalse(self.calls(db))
        if SECURE:
            from depvoyage import hub

            payload = hub.export(self.db, self.root, "shop", source=True)
            path = self.home / "hub.sqlite"
            hub.prepare(path, None, True)
            with closing(sqlite3.connect(path)) as db, db:
                hub.apply(db, *hub.load(payload))
                self.assertEqual(self.calls(db), self.calls(self.db))
