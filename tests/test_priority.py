"""Regression and negative controls for cross-service evidence."""

import importlib.util
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, git_sources, graph, java_analysis


def has(*names):
    return all(importlib.util.find_spec(n) for n in names)


class PriorityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, path, body):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(body)
        return file

    def git(self, *args):
        subprocess.run(
            [
                "git",
                "-C",
                str(self.root / "repo"),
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

    def index(self, **kwargs):
        result = engine.index(self.db, self.root, **kwargs)
        self.assertFalse(result["errors"])
        return result["reindexed"]

    def path(self, src, dst):
        return graph.run(self.db, "find_path", node=src, end=dst, direction="forward")["evidence"]

    def test_imports_in_class_methods(self):
        self.write("shop/ops.py", "def cancel(): pass\n")
        self.write(
            "shop/api.py",
            """from .ops import cancel
class A:
    @classmethod
    def execute(cls):
        cancel()
class B:
    async def execute(self, cancel):
        cancel()
class C:
    async def execute(self):
        return cancel()
""",
        )
        self.index()
        dest = "python:shop/ops.py.cancel"
        for cls, line in (("A", 5), ("C", 11)):
            path = self.path(f"python:shop/api.py.{cls}.execute", dest)
            self.assertEqual([e["line"] for e in path], [line])
        self.assertFalse(self.path("python:shop/api.py.B.execute", dest))
        self.write("shop/ops.py", "def refund(): pass\n")
        self.assertEqual(self.index(), 1)
        self.assertFalse(self.path("python:shop/api.py.A.execute", dest))

    @unittest.skipUnless(
        has("tree_sitter", "tree_sitter_typescript")
        and shutil.which("node")
        and (Path(__file__).resolve().parents[1] / "depvoyage/compiler/node_modules/typescript").exists(),
        "Requires TS compiler",
    )
    def test_step_factory(self):
        source = """import {createStep as make} from '@medusajs/framework/workflows-sdk'
export const release = make('release', async () => {})
"""
        self.write("service/step.ts", source)
        self.write(
            "service/order.ts",
            """import {createWorkflow} from '@medusajs/framework/workflows-sdk'
import {release as step} from './step'
export const cancel = createWorkflow('cancel', () => {
  step({})
})
""",
        )
        self.index(typescript=True)
        start = "typescript:service/order.ts.cancel"
        end = "typescript:service/step.ts.release"
        self.assertEqual([(e["relation"], e["line"]) for e in self.path(start, end)], [("ts_workflow", 4)])
        self.write("service/step.ts", source.replace("@medusajs/framework/workflows-sdk", "unrelated"))
        self.index(typescript=True)
        self.assertFalse(self.path(start, end))

    @unittest.skipUnless(has("yaml"), "Requires PyYAML")
    def test_deployment_scope_ports_and_git_refresh(self):
        source = """apiVersion: apps/v1
kind: Deployment
metadata: {name: shop}
spec:
  template:
    metadata: {labels: {app: shop}}
    spec:
      containers:
      - env:
        - {name: BILLING_ADDR, value: 'billing:9000'}
---
apiVersion: v1
kind: Service
metadata: {name: billing}
spec: {ports: [{port: 9000}], selector: {app: bill, tier: external}}
---
apiVersion: apps/v1
kind: Deployment
metadata: {name: processor}
spec:
  template:
    metadata: {labels: {app: bill, tier: external, extra: yes}}
"""
        self.write("repo/k8s/services.yaml", source)
        self.write("repo/k8s/secret.yaml", "kind: Secret\nstringData: {key: sensitive}\n")
        self.write("other/k8s/services.yaml", source)
        self.index()
        src = "k8s:repo/default/Deployment/shop"
        dst = "k8s:repo/default/Deployment/processor"
        self.assertEqual(
            [e["relation"] for e in self.path(src, dst)],
            ["configured_address", "service_dns", "selects_workload"],
        )
        self.assertFalse(self.path(src, dst.replace("repo", "other")))
        self.assertNotIn("sensitive", str(self.db.execute("SELECT * FROM excerpts").fetchall()))
        for bad in (
            source.replace("billing:9000", "billing:9001"),
            source.replace("tier: external, extra", "tier: internal, extra"),
            source.replace("name: processor", "name: processor, namespace: separate"),
        ):
            self.write("repo/k8s/services.yaml", bad)
            self.index()
            self.assertFalse(self.path(src, dst))
        self.write("repo/k8s/services.yaml", source)

        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "manifest")
        self.index(git_mode=True)
        self.assertTrue(self.path(src, dst))
        self.git("rm", "-q", "k8s/services.yaml")
        self.git("commit", "-qm", "delete")
        self.index(git_mode=True)
        self.assertFalse(self.path(src, dst))

    @unittest.skipUnless(has("tree_sitter", "tree_sitter_java"), "Requires Java grammar")
    def test_source_set_git_reads(self):
        paths = [
            "repo/a/src/main/java/A.java",
            "repo/a/src/main/java/B.java",
            "repo/a/src/test/java/C.java",
            "repo/b/src/main/java/D.java",
        ]
        for path in paths:
            self.write(path, "class " + Path(path).stem + " {}")
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "base")
        with patch.object(java_analysis, "compile_files", return_value={}) as compiler:
            self.assertEqual(self.index(java_modules=True, git_mode=True), 4)
            self.assertEqual(compiler.call_count, 3)
            self.write(paths[0], "class A { int id; }")
            self.git("commit", "-qam", "edit")
            reads = []
            original = git_sources.blobs

            def monitor(repo, entries):
                for name, data in original(repo, entries):
                    if data is not None:
                        reads.append("repo/" + name)
                    yield name, data

            with patch.object(git_sources, "blobs", monitor):
                self.assertEqual(self.index(java_modules=True, git_mode=True), 2)
                self.assertEqual(self.index(java_modules=True, git_mode=True), 0)
            self.assertCountEqual(reads, paths[:2])
            self.assertEqual(compiler.call_count, 4)
            self.assertEqual(set(compiler.call_args.args[0]), set(paths[:2]))
            groups = ["repo/a/src/main/java,repo/b/src/main/java"]
            self.assertEqual(self.index(java_groups=groups, git_mode=True), 4)
            for old, new in [(None, "E"), ("E", "F"), ("F", None)]:
                if old:
                    (self.root / paths[3]).with_name(old + ".java").unlink()
                if new:
                    self.write(paths[3].replace("D.java", new + ".java"), "class " + new + " {}")
                self.git("add", "-A")
                self.git("commit", "-qm", "change sibling")
                reads.clear()
                with patch.object(git_sources, "blobs", monitor):
                    self.index(java_groups=groups, git_mode=True)
                expected = [paths[0], paths[1], paths[3]]
                if new:
                    expected.append(paths[3].replace("D.java", new + ".java"))
                self.assertCountEqual(reads, expected)
                self.assertCountEqual(compiler.call_args.args[0], expected)
                fresh = sqlite3.connect(":memory:")
                try:
                    engine.index(fresh, self.root, True, java_groups=groups)
                    for table in ("files", "edges", "bindings", "call_gaps"):
                        self.assertCountEqual(self.db.execute(f"SELECT * FROM {table}"),
                                              fresh.execute(f"SELECT * FROM {table}"))
                finally:
                    fresh.close()
        self.assertNotEqual(
            engine.compilation_unit("src/main/java/A.java", True),
            engine.compilation_unit("src/test/java/A.java", True),
        )

    @unittest.skipUnless(has("tree_sitter", "tree_sitter_java"), "Requires Java grammar")
    def test_source_set_refresh(self):
        a = "repo/a/src/main/java/A.java"
        b = "repo/b/src/main/java/B.java"
        self.write(a, "class A {}")
        self.write(b, "class B {}")
        with patch.object(java_analysis, "compile_files", return_value={}) as compiler:
            self.assertEqual(self.index(java_modules=True), 2)
            self.assertEqual([list(c.args[0]) for c in compiler.call_args_list], [[a], [b]])
            self.write(a, "class A { int x; }")
            self.assertEqual(self.index(java_modules=True), 1)
            self.assertEqual(list(compiler.call_args.args[0]), [a])
            self.assertEqual(self.index(java_modules=True), 0)
            self.assertEqual(self.index(java=True), 2)
            self.assertEqual(set(compiler.call_args.args[0]), {a, b})

    @unittest.skipUnless(
        has("tree_sitter", "tree_sitter_java") and shutil.which("javac"), "Requires JDK and Java grammar"
    )
    def test_http_wrapper(self):
        client = """class Client {
  Object send(Object uri) {
    Object req=RequestEntity.post(uri).body(null);
    Object reply=rest.exchange(req, type);
    return reply;
  }
  Object target() { return new ServiceUri(new Hostname("carrier"), new Domain(domain), "/ship").toUri(); }
  void order(){ send(target()); }
}"""
        self.write("shop/Client.java", client)
        self.write("delivery/src/main/resources/application.properties", "spring.application.name=carrier\n")
        self.write(
            "delivery/src/main/java/Api.java",
            """class Api {
 @RequestMapping(value="/ship", method=RequestMethod.POST) void ship(){}
 @RequestMapping(value="/ship", method=RequestMethod.GET) void read(){}
}""",
        )
        self.index(java=True)
        src = "java:shop/Client.java.Client.order"
        dst = "java:delivery/src/main/java/Api.java.Api.ship"
        self.assertEqual([e["line"] for e in self.path(src, dst)], [8, 2])
        self.assertFalse(self.path(src, dst.replace(".ship", ".read")))
        self.write("shop/Client.java", client.replace('"carrier"', "dynamic"))
        self.index(java=True)
        self.assertFalse(self.path(src, dst))

    @unittest.skipUnless(has("tree_sitter", "tree_sitter_go", "yaml"), "Requires Go grammar and YAML")
    def test_go_transport(self):
        self.write("stock/docker-compose.yml", "services: {stock: {hostname: stock}}")
        go = """package stock
func NewStore() API { return &store{} }
func (s *store) Reserve(){}
func MakeReserveEndpoint(s API) Handler { return func(){ s.Reserve() } }
func MakeHandlers(s API) Bundle { return Bundle{ReserveEndpoint:MakeReserveEndpoint(s)} }
func Routes(e Bundle){ r.Methods("POST").Path("/hold").Handler(http.NewServer(ctx,e.ReserveEndpoint)) }
"""
        self.write("stock/store.go", go)
        self.index()
        src = "service-http:POST stock/hold"
        dst = "go:stock/store.go.store.Reserve"
        self.assertTrue(self.path(src, dst))
        self.assertIn(
            "go_http_handler", {f["relation"] for f in engine.query(self.db, "stock reserve")["evidence"]}
        )
        self.assertFalse(self.path(src.replace("POST", "GET"), dst))
        self.write("stock/store.go", go + "func NewOther() API {return &other{}}")
        self.index()
        self.assertFalse(self.path(src, dst))
