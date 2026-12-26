"""Service-boundary evidence, refresh and scope regressions."""

import importlib.util
import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, git_sources, graph

GO = """package main
import p "shop/gen"
func Buy() {
    client := p.NewBillingClient(conn)
    client.Charge(ctx, req)
}
func Register() {
    handler := &Server{}
    p.RegisterBillingServer(s, handler)
}
"""
METHOD = """package main
import p "shop/gen"
func (s *Server) Charge(ctx context.Context, arg *p.Request) {}
func (s *Fake) Charge(ctx context.Context, arg *p.Request) {}
"""
GENERATED = """package gen
const Billing_Charge_FullMethodName = "/acme.Billing/Charge"
"""
JS = """const grpc = require("@grpc/grpc-js")
const pkg = grpc.loadPackageDefinition(definition)
function pay(call, callback) {}
server.addService(pkg.acme.Billing.service, {charge: pay})
"""
PROTO = """syntax = "proto3";
package acme;
// service Bad { rpc Charge(Req) returns (Res); }
service Billing {
  rpc Charge(Req) returns (Res);
}
"""
CALLER = "go:shop/api.go.Buy"
RPC = "grpc:acme.Billing/Charge"
SERVER = "go:shop/service.go.Server.Charge"
NODE = "javascript:payment/index.js.pay"


def installed(*modules):
    return all(importlib.util.find_spec(name) for name in modules)


class ServiceLinks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, name, source):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
        return path

    def refresh(self, git=False):
        result = engine.index(self.db, self.root, git)
        self.assertFalse(result["errors"])
        return result

    def fixture(self):
        self.write("shop/go.mod", "module shop\n")
        self.write("shop/api.go", GO)
        self.write("shop/gen/test_grpc.pb.go", GENERATED)
        self.write("shop/service.go", METHOD)

    def path(self, start, end):
        return graph.run(self.db, "find_path", node=start, end=end, direction="forward")["evidence"]

    def test_proto_contract(self):
        self.write("contracts/api.proto", PROTO)
        self.refresh()
        facts = self.path("proto:contracts/api.proto.Billing", RPC)
        self.assertEqual([(f["line"], f["provenance"]) for f in facts], [(5, "contract")])
        self.assertEqual(self.db.execute("SELECT count(*) FROM edges").fetchone()[0], 1)

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_go"), "Requires Go grammar")
    def test_registration_and_wire_identity(self):
        self.fixture()
        self.refresh()
        self.assertEqual(
            [(e["line"], e["provenance"]) for e in self.path(CALLER, SERVER)],
            [(5, "inferred"), (3, "inferred")],
        )
        self.assertFalse(self.path(CALLER, SERVER.replace("Server", "Fake")))
        for change in (
            GO.replace("client.Charge", "client = dynamic()\n    client.Charge"),
            GO.replace("RegisterBillingServer", "RegisterOtherServer"),
            GO.replace("shop/gen", "other/gen"),
        ):
            self.write("shop/api.go", change)
            self.refresh()
            self.assertFalse(self.path(CALLER, SERVER))
        self.write("shop/api.go", GO)
        self.write("shop/gen/duplicate_grpc.pb.go", GENERATED.replace("acme", "other"))
        self.refresh()
        self.assertFalse(self.path(CALLER, SERVER))

    @unittest.skipUnless(
        installed("tree_sitter", "tree_sitter_go", "tree_sitter_typescript"), "Requires optional grammars"
    )
    def test_mcp_scope_and_replacements(self):
        self.fixture()
        self.write("payment/index.js", JS)
        self.write("other/index.js", JS.replace("acme", "unrelated"))
        self.refresh()
        request = dict(
            jsonrpc="2.0",
            id=1,
            method="tools/call",
            params=dict(name="find_path", arguments=dict(node=CALLER, end=NODE, direction="forward")),
        )
        reply = json.loads(engine.dispatch(self.db, request)["result"]["content"][0]["text"])
        self.assertEqual([e["line"] for e in reply["evidence"]], [5, 4])
        self.assertFalse(self.path(CALLER, NODE.replace("payment", "other")))
        self.write("payment/index.js", JS.replace("charge: pay", "charge: choose()"))
        self.refresh()
        self.assertFalse(self.path(CALLER, NODE))
        self.write("payment/index.js", JS)
        self.refresh()
        graph.restrict(self.db, ["shop"])
        self.assertFalse(self.path(CALLER, NODE))
        self.assertTrue(self.path(CALLER, SERVER))

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_go"), "Requires Go grammar")
    def test_git_incremental(self):
        self.fixture()
        self.write("shop/api.proto", PROTO)
        self.write("shop/index.js", "// no registration")

        def git(*args):
            subprocess.run(
                [
                    "git",
                    "-C",
                    str(self.root / "shop"),
                    "-c",
                    "user.email=test@example.org",
                    "-c",
                    "user.name=Tests",
                    "-c",
                    "commit.gpgsign=false",
                    *args,
                ],
                check=True,
            )

        git("init", "-q")

        def snapshot(db):
            return db.execute("SELECT * FROM edges ORDER BY 1,2,3,4,5").fetchall()

        def check(count):
            git("add", "-A")
            git("commit", "-qm", "fixture")
            reads = []
            original = git_sources.blobs

            def monitor(repo, entries):
                for path, data in original(repo, entries):
                    if data is not None:
                        reads.append(path)
                    yield path, data

            with patch.object(git_sources, "blobs", monitor):
                self.assertEqual(self.refresh(True)["reindexed"], count)
                self.assertEqual(self.refresh(True)["reindexed"], 0)
            self.assertEqual(len(reads), count)
            with closing(sqlite3.connect(":memory:")) as db:
                engine.index(db, self.root, True)
                self.assertEqual(snapshot(self.db), snapshot(db))

        check(6)
        self.assertTrue(self.path(CALLER, SERVER))
        file = self.root / "shop/gen/test_grpc.pb.go"
        file.write_text(GENERATED.replace("acme", "beta"))
        check(1)
        self.assertFalse(self.path(CALLER, RPC))
        renamed = file.rename(file.with_name("other_grpc.pb.go"))
        check(1)
        renamed.unlink()
        check(0)
        self.assertFalse(self.path(CALLER, SERVER))

    @unittest.skipUnless(
        installed("tree_sitter", "tree_sitter_java", "yaml"), "Requires Java grammar and YAML"
    )
    def test_service_name_and_route(self):
        config = self.write(
            "owners/src/main/resources/application.yml", "spring:\n  application:\n    name: owners\n"
        )
        self.write(
            "owners/src/main/java/Owners.java",
            """@RequestMapping("/owners")
class Owners {
    @GetMapping("/{id}") Owner read() {}
    @PostMapping("/{id}") Owner add() {}
}
""",
        )
        source = """class Client {
 WebClient.Builder client;
 String base = "http://owners/";
 void run() { client.build().get()
     .uri(base + "owners/{ownerId}?expand=true", id); }
}
"""
        self.write("shop/Client.java", source)
        self.refresh()
        start = "java:shop/Client.java.Client.run"
        end = "java:owners/src/main/java/Owners.java.Owners.read"
        self.assertEqual([e["line"] for e in self.path(start, end)], [5, 3])
        self.assertFalse(self.path(start, end.replace("read", "add")))
        with_setter = source.replace(
            "void run()", "void setBase(String base){ this.base=base; }\n void run()"
        )
        self.write("shop/Client.java", with_setter)
        self.refresh()
        client = self.path(start, end)[0]
        self.assertTrue(client["conditional"])
        self.assertEqual(client["default_line"], 3)
        for different in (
            with_setter.replace("void setBase", "Client"),
            with_setter.replace("void run()", "void run(String base)"),
            with_setter.replace("this.base=base;", 'this.base=base; this.base="other";'),
        ):
            self.write("shop/Client.java", different)
            self.refresh()
            self.assertFalse(self.path(start, end))
        self.write("shop/Client.java", source.replace("void run()", "void run(String base)"))
        self.refresh()
        self.assertFalse(self.path(start, end))
        self.write("shop/Client.java", source.replace("base +", "unknown +"))
        self.refresh()
        self.assertFalse(self.path(start, end))
        self.write("shop/Client.java", source)
        config.write_text("spring:\n  application:\n    name: other\n")
        self.refresh()
        self.assertFalse(self.path(start, end))
