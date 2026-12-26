"""Signed publication, incremental merging, shared access and pull request reports."""

import asyncio
import gzip
import hashlib
import hmac
import importlib.util
import io
import json
import os
import sqlite3
import subprocess
import sys
import time
import unittest
from contextlib import closing, redirect_stdout
from unittest.mock import patch

from tests.support import comparable
from depvoyage import (
    audit_export,
    checkouts,
    context,
    engine,
    gateway,
    graph,
    java_context,
    metrics,
    pr_report,
    web,
)
from tests.test_enterprise import Workspace

SECURE = importlib.util.find_spec("jwt") and importlib.util.find_spec("cryptography")
CART = 'import requests\ndef call(): return requests.get("http://orders/orders")\n'
ORDERS = 'app=FastAPI()\n@app.get("/orders")\ndef read(): return helper()\ndef helper(): return 1\n'


def commit(repo, stamp):
    env = dict(os.environ, GIT_AUTHOR_DATE=f"{stamp} +0000", GIT_COMMITTER_DATE=f"{stamp} +0000")
    settings = ["-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
    if not (repo / ".git").exists():
        subprocess.run(["git", "-C", str(repo), "init", "-q", "-b", "main"], check=True)
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(
        ["git", "-C", str(repo), *settings, "commit", "-qm", "x", "--allow-empty"], check=True, env=env
    )
    return subprocess.check_output(["git", "-C", str(repo), "rev-parse", "HEAD"], text=True).strip()


@unittest.skipUnless(SECURE, "Install requirements/identity.txt")
class Hub(Workspace):
    def setUp(self):
        super().setUp()
        from depvoyage import hub

        self.hub = hub
        self.key = self.home / "key.pem"
        self.policy = self.home / "policy.json"
        self.entry = {"public_key": hub.keygen(self.key), "repositories": ["orders", "cart", "team-*"]}
        self.set_policy()
        self.graph = self.home / "graph.sqlite"
        self.store = self.open()
        self.stamp = 1_700_000_000

    def open(self):
        store = self.hub.Store(os.environ.get("DEPVOYAGE_TEST_POSTGRES") or self.home / "store.sqlite")
        self.addCleanup(store.close)
        with store.transaction() as run:
            run("DELETE FROM hub_bundles")
            run("DELETE FROM hub_pending")
            run("DELETE FROM hub_revisions")
            run("DELETE FROM hub_deployments")
            run("UPDATE hub_state SET sequence=0")
        return store

    def set_policy(self, **extra):
        self.policy.write_text(json.dumps({"keys": {"ci": self.entry}, **extra}))
        self.policy.chmod(0o600)

    def bundle(self, repository, files, stamp=None, code=False, scip=None, **options):
        workspace = self.home / ("ci-" + repository)
        self.write({f"{repository}/{name}": body for name, body in files.items()}, workspace)
        self.stamp += 10
        commit(workspace / repository, stamp or self.stamp)
        with closing(sqlite3.connect(":memory:")) as db:
            engine.index(db, workspace, True, code=code)
            if scip:
                head = db.execute("SELECT head FROM revisions").fetchone()[0]
                java_context.ingest(db, scip, repository + "/", head)
            return self.hub.export(db, workspace, repository, **options)

    def publish(self, payload, **options):
        sealed = self.hub.seal(payload, "ci", self.hub.private_key(self.key))
        header, _, body = self.hub.unseal(self.hub.policy_file(self.policy), sealed)
        return self.store.put(header, body, **options)

    def query(self, name, allow=None, **arguments):
        with closing(sqlite3.connect(self.graph)) as db:
            graph.restrict(db, allow)
            return graph.run(db, name, **arguments)

    def callers(self):
        found = self.query("impact_summary", node="python:orders/api.py.read")
        return [group["service"] for group in found["groups"]]

    def test_published_observation_uses_its_own_citation(self):
        item = dict(
            source="service:orders",
            relation="observed_publish",
            target="topic:east/order",
            observed_at="2026-01-01T00:00:00Z",
            environment="test",
        )
        payload = self.bundle("orders", {"runtime.depvoyage.jsonl": json.dumps(item)})
        self.publish(payload)
        self.hub.sync(self.store, self.graph)
        pairs = self.query("reconcile", node="service:orders")["pairs"]
        self.assertEqual(pairs[0]["last_seen"], {"test": item["observed_at"]})
        rows = gzip.decompress(payload).splitlines()
        for i, row in enumerate(rows[1:], 1):
            if json.loads(row)[0] == "excerpts":
                rows[i] = row.replace(b"topic:east", b"topic:west")
        with self.assertRaisesRegex(ValueError, "observation"):
            self.hub.load(gzip.compress(b"\n".join(rows) + b"\n"))

    def test_shared_database_evidence_retains_both_grants(self):
        target = "table:shared/orders"
        record = dict(source="service:orders", target=target)
        self.publish(
            self.bundle(
                "orders",
                {
                    "depvoyage.services.json": {
                        "services": [{"path": ".", "name": "orders", "database": "shared"}]
                    },
                    "query.sql": "SELECT * FROM orders;",
                    "catalog.depvoyage.jsonl": dict(record, relation="declared_read"),
                },
            )
        )
        self.publish(
            self.bundle(
                "cart",
                {
                    "runtime.depvoyage.jsonl": dict(
                        record,
                        relation="observed_read",
                        observed_at="2026-01-01T00:00:00Z",
                        environment="test",
                    ),
                },
            )
        )
        self.hub.sync(self.store, self.graph)
        for node in ("service:orders", target):
            all_sources = self.query("reconcile", node=node)
            self.assertEqual(len(all_sources["pairs"]), 1)
            self.assertEqual(all_sources["pairs"][0]["signals"], ["declared", "observed", "static"])
            code = self.query("reconcile", ["orders"], node=node)
            self.assertEqual(code["pairs"][0]["signals"], ["declared", "static"])
            self.assertNotIn("cart/runtime", str(code))
            telemetry = self.query("reconcile", ["cart"], node=node)
            self.assertEqual(telemetry["pairs"][0]["signals"], ["observed"])
            self.assertNotIn("orders/query", str(telemetry))

    @unittest.skipUnless(
        importlib.util.find_spec("tree_sitter_java") and importlib.util.find_spec("yaml"), "Java and YAML"
    )
    def test_config_prefix_cannot_be_set_by_another_publisher(self):
        files = {
            "src/main/resources/application.yml": "spring.application.name: orders",
            "src/main/java/Orders.java": 'class Orders { @GetMapping("/find") String find(){return "";} }',
        }
        self.publish(self.bundle("orders", files))
        setting = "src/main/resources/shared/orders.yml"
        self.publish(self.bundle("cart", {setting: "server.servlet.context-path: /foreign"}))
        self.hub.sync(self.store, self.graph)

        def located(path):
            return self.query("locate_code", query="GET " + path, kind="implementations")["matches"]

        self.assertFalse(located("/foreign/find"))
        self.publish(self.bundle("orders", {**files, setting: "server.servlet.context-path: /local"}))
        self.hub.sync(self.store, self.graph)
        self.assertFalse(located("/foreign/find"))
        self.assertEqual(located("/local/find")[0]["path"], "orders/src/main/java/Orders.java")

    def test_governed_publication(self):
        from depvoyage import governance
        from tests.test_governance import caller

        payload = self.bundle("orders", {"api.py": ORDERS})
        self.publish(payload)
        self.hub.sync(self.store, self.graph)
        head = self.hub.load(payload)[0]["revision"]
        entry = dict(revision=head, domain="shop", owner="orders", reviewers=[caller("orders")])
        plan = dict(
            version=1,
            change="orders",
            base="a" * 40,
            head=head,
            environment="",
            max_sync_age_seconds=60,
            paths=["orders/api.py"],
            repositories={"orders": entry},
        )
        state = self.home / "reviews.sqlite"
        governance.register(state, plan)
        with governance.store(state, write=True) as records, closing(sqlite3.connect(self.graph)) as db:
            governance.review(
                records,
                db,
                ["orders"],
                {"impact_summary"},
                caller("orders"),
                True,
                "record",
                dict(
                    repo="orders",
                    version=1,
                    serial=0,
                    stage="verified",
                    evidence="run 7",
                    bundle=self.store.manifest()["orders"][2],
                ),
            )
        self.assertEqual(governance.evaluate(state, self.graph, 1, "a" * 40, head)["decision"], "pass")
        self.store.pending("orders", "b" * 40)
        self.hub.sync(self.store, self.graph)
        self.assertEqual(governance.evaluate(state, self.graph, 1, "a" * 40, head)["decision"], "hold")

    def test_enterprise_review(self):
        revisions = {}
        for name, files in [("orders", {"api.py": ORDERS}), ("cart", {"run.py": CART})]:
            payload = self.bundle(name, files)
            revisions[name] = self.hub.load(payload)[0]["revision"]
            self.publish(payload)
        self.hub.sync(self.store, self.graph)
        manifest = self.home / "expected.json"
        config = dict(environment="", repositories=revisions, max_sync_age_seconds=3600)
        args = [sys.executable, "-m", "depvoyage", "--db", self.graph]
        review = ["enterprise-review", "--expect", manifest, "orders/api.py"]

        def run():
            manifest.write_text(json.dumps(config))
            return json.loads(subprocess.check_output([*args, *review, "--json"]))

        result = run()
        workspace = web.Workspace(self.home, demo=False, shared=self.graph)
        self.assertTrue(workspace.run("summary", "shared")["enterprise"])
        paths = ["orders/api.py"]
        with self.assertRaisesRegex(ValueError, "manifest"):
            workspace.run("change_review", "shared", args={"paths": paths})
        draft = workspace.run(
            "change_review", "shared", args={"paths": paths, "manifest": manifest.read_text()}
        )
        self.assertEqual(comparable(draft["report"]), comparable(result))
        self.assertEqual(draft["markdown"], subprocess.check_output(args + review, text=True).rstrip())
        self.assertTrue(result["advisory"])
        self.assertEqual([r["status"] for r in result["publication"]["repositories"]], ["matched"] * 2)
        self.assertIn("cart/run.py:", subprocess.check_output(args + review, text=True))
        revisions["orders"] = "b" * 40
        revisions["support"] = "c" * 40
        del revisions["cart"]
        result = run()
        self.assertIn("check_publications", result["gaps"])
        self.assertEqual(
            [r["status"] for r in result["publication"]["repositories"]],
            ["unlisted", "revision_mismatch", "missing"],
        )
        self.store.pending("orders", "b" * 40)
        self.hub.sync(self.store, self.graph)
        with closing(sqlite3.connect(self.graph)) as db, db:
            db.execute("UPDATE metadata SET value='2000-01-01T00:00:00+00:00' WHERE key='hub_synced_at'")
        result = run()
        self.assertEqual(result["publication"]["repositories"][1]["status"], "pending")
        self.assertIn("check_sync_time", result["gaps"])
        for flags, body in [
            (["--allow", "orders"], json.dumps(config)),
            ([], json.dumps(dict(config, environment="prod"))),
            ([], '{"repositories":{}, "repositories":{}}'),
            ([], json.dumps(dict(config, repositories={"orders": "short"}))),
        ]:
            manifest.write_text(body)
            error = subprocess.run(args + flags + review, capture_output=True, text=True)
            self.assertEqual(error.returncode, 2, error.stderr)
            self.assertFalse(error.stdout)
            self.assertNotIn("cart", error.stderr)

    def test_incremental_graph(self):
        self.assertEqual(
            self.publish(self.bundle("orders", {"api.py": ORDERS, "CODEOWNERS": "* @shop/orders\n"})),
            "published",
        )
        cart = self.bundle("cart", {"run.py": CART, "CODEOWNERS": "* @shop/cart\n"})
        self.assertEqual(self.publish(cart), "published")
        self.assertEqual(self.publish(cart), "unchanged")
        self.assertEqual(sorted(self.hub.sync(self.store, self.graph)["applied"]), ["cart", "orders"])
        self.assertEqual(self.callers(), ["cart"])
        self.assertEqual(self.hub.sync(self.store, self.graph)["applied"], [])
        # Only the changed repository is applied. Its links to unchanged peers follow.
        self.publish(self.bundle("cart", {"run.py": CART.replace('/orders"', '/other"')}))
        self.assertEqual(self.hub.sync(self.store, self.graph)["applied"], ["cart"])
        self.assertEqual(self.callers(), [])
        self.publish(self.bundle("cart", {"run.py": CART}))
        self.hub.sync(self.store, self.graph)
        rebuilt = self.home / "clean.sqlite"
        self.hub.sync(self.store, rebuilt)
        with closing(sqlite3.connect(self.graph)) as one, closing(sqlite3.connect(rebuilt)) as two:
            for table in ("files", "edges", "bindings", "words", "revisions", "history", "occurrences"):
                rows = [sorted(db.execute(f"SELECT * FROM {table}"), key=repr) for db in (one, two)]
                self.assertEqual(*rows, table)
        self.assertEqual(self.graph.stat().st_mode & 0o777, 0o600)
        self.assertTrue(self.store.remove("cart"))
        self.assertEqual(self.hub.sync(self.store, self.graph)["removed"], ["cart"])
        self.assertEqual(self.callers(), [])

    def test_library_symbols_reach_older_consumers(self):
        """One DTO change finds the package users and the exact files that use the class."""

        def scip(path, version, role, line=1):
            name = "semanticdb maven com.acme:orders-api " + version + " com/acme/OrderDto#"
            row = {"range": [line, 0, 5], "symbol": name, "symbolRoles": role}
            return {"documents": [{"relativePath": path, "occurrences": [row]}]}

        pom = (
            "<project><groupId>com.acme</groupId><artifactId>{}</artifactId><version>1</version>{}</project>"
        )
        uses = (
            "<dependencies><dependency><groupId>com.acme</groupId><artifactId>orders-api</artifactId>"
            "<version>1.4.1</version></dependency></dependencies>"
        )
        dto = "src/main/java/com/acme/OrderDto.java"
        use = "src/main/java/com/acme/Cart.java"
        java = "class X {\n int a;\n}\n"
        self.publish(
            self.bundle(
                "orders", {"pom.xml": pom.format("orders-api", ""), dto: java}, scip=scip(dto, "1.4.2", 1)
            )
        )
        self.publish(
            self.bundle("cart", {"pom.xml": pom.format("cart", uses), use: java}, scip=scip(use, "1.4.1", 0))
        )
        self.publish(self.bundle("team-b", {"pom.xml": pom.format("b", uses)}))
        self.hub.sync(self.store, self.graph)
        found = self.query("impact_summary", path="orders/" + dto)
        by_name = {g["service"]: g["relations"] for g in found["groups"]}
        self.assertEqual(by_name, {"cart": ["depends_on", "uses_symbol"], "team-b": ["depends_on"]})
        symbol = "symbol:maven com.acme:orders-api com/acme/OrderDto#"
        found = self.query("references", node=symbol, kind="consumers")["evidence"]
        self.assertEqual([(e["path"], e["line"]) for e in found], [("cart/" + use, 2)])
        # Revising the consumer without its symbols removes the old link.
        self.publish(self.bundle("cart", {"pom.xml": pom.format("cart", uses), use: java + "\n"}))
        self.hub.sync(self.store, self.graph)
        self.assertEqual(self.query("references", node=symbol, kind="consumers")["evidence"], [])

    def test_impact_crosses_several_services(self):
        """web calls cart, and cart calls orders through an inner helper."""
        cart = (
            "import requests\napp=FastAPI()\n"
            '@app.get("/cart")\ndef cart():\n    return load()\n'
            'def load():\n    return requests.get("http://orders/orders")\n'
            "def dynamic(url):\n    return requests.get(url)\n"
        )
        self.publish(self.bundle("orders", {"api.py": ORDERS}))
        self.publish(self.bundle("cart", {"api.py": cart}))
        self.publish(self.bundle("team-web", {"w.py": CART.replace("orders/orders", "cart/cart")}))
        self.hub.sync(self.store, self.graph)
        found = self.query("impact_summary", node="python:orders/api.py.read")
        self.assertEqual([g["service"] for g in found["groups"]], ["cart", "team-web"])
        self.assertEqual(found["unresolved_calls"], {"total": 1, "services": 1})
        status = self.query("index_status")
        self.assertEqual((status["unresolved_targets"], status["skipped"]), (1, None))

    def test_source_needs_both_sides(self):
        files = {
            "api.py": ORDERS,
            "application.yml": "topic: order.created\ndb:\n  password: hunter2\n  user: app\n",
        }
        self.publish(self.bundle("orders", files, code=True, source=True))
        self.publish(self.bundle("cart", {"run.py": CART}))
        self.hub.sync(self.store, self.graph)
        with self.assertRaises(ValueError):
            self.query("search_code", query="helper")
        other = self.home / "source.sqlite"
        self.hub.sync(self.store, other, None, True)
        self.graph = other
        hit = self.query("search_code", query="order.created", strategy="literal")["matches"][0]
        self.assertEqual((hit["path"], hit["line"]), ("orders/application.yml", 1))
        lines = self.query("file_at", path=hit["path"], revision_id=hit["digest"], line=1)["untrusted_lines"]
        self.assertIn("  password: [redacted]", lines)
        self.assertIn("  user: app", lines)
        self.assertEqual(self.query("find_symbol", symbol="helper")["matches"][0]["path"], "orders/api.py")
        self.assertEqual(self.query("search_code", ["cart"], query="helper")["matches"], [])
        self.assertEqual(
            self.query("file_history", path="orders/api.py")["commits"][0]["untrusted_subject"], "x"
        )
        self.assertEqual(self.query("file_history", ["cart"], path="orders/api.py")["status"], "unknown_path")
        # A later bundle without source removes the old text.
        self.publish(self.bundle("orders", {"api.py": ORDERS + "y = 1\n"}))
        self.hub.sync(self.store, other, None, True)
        self.assertEqual(self.query("search_code", query="helper")["matches"], [])
        self.assertIsNone(self.query("file_history", path="orders/api.py")["commits"][0]["untrusted_subject"])
        self.assertEqual(len(self.query("file_history", path="orders/")["commits"]), 2)

    def test_deployed_versions(self):
        prod = self.home / "prod.sqlite"
        self.publish(self.bundle("orders", {"api.py": ORDERS}))
        first = self.bundle("cart", {"run.py": CART})
        self.publish(first)
        old = self.hub.load(first)[0]["revision"]
        orders = self.store.bundle("orders")[0]
        self.assertEqual(self.store.deploy("prod", "orders", orders, 100), "deployed")
        self.assertEqual(self.store.deploy("prod", "cart", old, 100), "deployed")
        # The newest cart no longer calls orders, but production still does.
        self.publish(self.bundle("cart", {"run.py": "x = 1\n"}))
        self.hub.sync(self.store, self.graph)
        self.hub.sync(self.store, prod, "prod")
        self.assertEqual(self.callers(), [])
        latest, self.graph = self.graph, prod
        self.assertEqual(self.callers(), ["cart"])
        with self.assertRaises(PermissionError):
            self.hub.sync(self.store, prod, "staging")
        # A deployment can arrive before its facts. Keep the last known version and say so.
        later = self.bundle("cart", {"run.py": "x = 2\n"})
        revision = self.hub.load(later)[0]["revision"]
        self.assertEqual(self.store.deploy("prod", "cart", revision, 200), "awaiting_facts")
        self.assertEqual(self.store.deploy("prod", "cart", old, 150), "superseded")
        self.assertEqual(self.hub.sync(self.store, prod, "prod")["pending"], 1)
        self.assertEqual(self.callers(), ["cart"])
        self.assertEqual(self.query("index_status")["stale_repositories"], ["cart"])
        self.publish(later)
        self.assertEqual(self.hub.sync(self.store, prod, "prod")["applied"], ["cart"])
        self.assertEqual(self.callers(), [])
        # A rollback uses the retained facts.
        self.assertEqual(self.store.deploy("prod", "cart", old, 300), "deployed")
        self.hub.sync(self.store, prod, "prod")
        self.assertEqual(self.callers(), ["cart"])
        self.assertTrue(self.store.remove("cart"))
        self.assertEqual(self.hub.sync(self.store, prod, "prod")["removed"], ["cart"])
        self.graph = latest

    def test_deployed_commits_outlive_retention(self):
        payload = self.bundle("orders", {"api.py": ORDERS})
        self.publish(payload)
        old = self.hub.load(payload)[0]["revision"]
        self.store.deploy("prod", "orders", old, 1)
        with patch.object(self.hub, "KEEP_REVISIONS", 2):
            for i in range(4):
                self.publish(self.bundle("orders", {"api.py": ORDERS + f"x = {i}\n"}))
        with self.store.transaction() as run:
            kept = [r for (r,) in run("SELECT revision FROM hub_revisions").fetchall()]
        self.assertEqual(len(kept), 3)
        self.assertIn(old, kept)

    def test_signed_deployments(self):
        private = self.hub.private_key(self.key)

        def send(environment="prod", repository="orders", kind=self.hub.DEPLOYMENT, at=None):
            body = self.hub.deployment(environment, repository, "a" * 40, at)
            return self.call("/v1/deployments", self.hub.seal(body, "ci", private, kind))[0]

        self.assertEqual(send(), 403)
        self.entry["environments"] = ["prod"]
        self.set_policy()
        self.assertEqual(send(), 200)
        self.assertEqual(send("staging"), 403)
        self.assertEqual(send(repository="other"), 403)
        self.assertEqual(send(kind=self.hub.FORMAT), 403)
        self.assertEqual(send(at=int(time.time()) + 9999), 400)
        self.assertEqual(send("Prod"), 400)

    def test_bundle_omits_source(self):
        payload = self.bundle(
            "orders", {"api.py": ORDERS + 'TOKEN = "hunter2"\n', "notes.md": "private https://x.example"}
        )
        body = gzip.decompress(payload).decode()
        for text in ("hunter2", "private", "FastAPI", "helper"):
            self.assertNotIn(text, body)
        body = gzip.decompress(self.bundle("orders", {}, excerpts=True)).decode()
        self.assertIn("@app.get", body)

    def test_equal_timestamps_follow_parent_order(self):
        old = self.bundle("orders", {"api.py": ORDERS}, stamp=1700000000)
        new = self.bundle("orders", {"api.py": ORDERS + "x=2"}, stamp=1700000000)
        self.assertEqual(self.publish(old), "published")
        self.assertEqual(self.publish(new), "published")
        self.assertEqual(self.publish(old), "superseded")
        self.assertEqual(self.store.bundle("orders")[0], self.hub.load(new)[0]["revision"])

    def test_restore_reconciles_deleted_and_reused_sequences(self):
        old = self.bundle("orders", {"api.py": ORDERS})
        self.publish(old)
        self.publish(self.bundle("cart", {"run.py": CART}))
        self.hub.sync(self.store, self.graph)
        new = self.bundle("orders", {"api.py": ORDERS + "x=2"})
        with closing(self.hub.Store(self.home / "restored")) as restored:
            restored.put(self.hub.load(new)[0], new)
            result = self.hub.sync(restored, self.graph)
            self.assertEqual(result["removed"], ["cart"])
            self.assertEqual(result["applied"], ["orders"])
            self.assertEqual(
                self.query("index_status")["revisions"], {"orders/": self.hub.load(new)[0]["revision"]}
            )
            restored.pending("orders", "b" * 40)
            workspace = web.Workspace(self.home, demo=False, shared=self.graph)
            first = workspace.run("freshness", "shared")
            self.hub.sync(restored, self.graph)
            second = workspace.run("freshness", "shared")
            self.assertEqual(first["refreshed"], second["refreshed"])
            self.assertTrue(second["synced"])
            self.assertEqual(second["repositories"][0]["status"], "pending")
            self.assertIn(
                "stale_repository", self.query("impact_summary", path="orders/api.py")["search_incomplete"]
            )
            with self.assertRaises(ValueError):
                workspace.run("refresh", "shared")

    def test_order_and_pending(self):
        new = self.bundle("orders", {"api.py": ORDERS})
        old = self.bundle("orders", {"api.py": "x = 1\n"}, stamp=1_600_000_000)
        self.assertEqual(self.publish(new), "published")
        self.assertEqual(self.publish(old), "superseded")
        self.assertEqual(self.publish(old, replace=True), "published")
        self.publish(new)
        self.assertEqual(self.store.pending("orders", "b" * 40), "pending")
        self.assertEqual(self.store.pending("orders", "c" * 40, 1), "current")
        self.assertEqual(self.store.pending("none", "b" * 40), "unknown_repository")
        self.hub.sync(self.store, self.graph)
        self.assertEqual(self.query("index_status")["stale_repositories"], ["orders"])
        self.assertEqual(self.query("index_status", ["cart"])["stale_repositories"], [])

    def forge(self, change):
        lines = [
            json.loads(line)
            for line in gzip.decompress(self.bundle("orders", {"api.py": ORDERS})).splitlines()
        ]
        change(lines)
        lines[0]["rows"] = len(lines) - 1
        return gzip.compress("".join(json.dumps(line) + "\n" for line in lines).encode())

    def test_untrusted_bundles(self):
        payload = self.bundle("orders", {"api.py": ORDERS})
        sealed = self.hub.seal(payload, "ci", self.hub.private_key(self.key))
        policy = self.hub.policy_file(self.policy)
        for broken in (sealed[:-1] + b"x", payload, b"{}\n" + payload, sealed.replace(b'"ci"', b'"no"')):
            with self.assertRaises(PermissionError):
                self.hub.unseal(policy, broken)
        self.entry["repositories"] = ["cart"]
        self.set_policy()
        with self.assertRaises(PermissionError):
            self.hub.unseal(self.hub.policy_file(self.policy), sealed)
        outside = json.dumps({"name": "x", "path": "cart/"})
        for row in (
            ["edges", "cart/a.py", "a", "handles", "b", 1],
            ["edges", "orders/../cart/a.py", "a", "handles", "b", 1],
            ["edges", "orders/a.py", "a", "invented", "b", 1],
            ["edges", "orders/a.py", "a", "http_client", "b", 1],
            ["bindings", "orders/a.py", "[1]", "svc_url", "x", 1],
            ["bindings", "orders/a.py", outside, "svc_declared", "x", 1],
            ["metadata", "orders/a.py"],
        ):
            with self.assertRaises(ValueError, msg=row):
                self.hub.load(self.forge(lambda lines, row=row: lines.append(row)))
        with self.assertRaises(ValueError):
            self.hub.load(self.forge(lambda lines: lines[0].update(index_format="1")))
        with self.assertRaises(ValueError):
            self.hub.load(payload[:-20])

    def test_failure_isolation(self):
        self.publish(self.bundle("orders", {"api.py": ORDERS}))
        self.publish(self.bundle("cart", {"run.py": CART}))
        self.hub.sync(self.store, self.graph)
        # This row passes schema validation and then breaks a resolver.
        self.publish(self.bundle("orders", {"go.mod": "module x\n", "api.py": ORDERS}))
        self.hub.sync(self.store, self.graph)
        lines = [json.loads(v) for v in gzip.decompress(self.store.bundle("orders")[3]).splitlines()]
        lines.append(["bindings", "orders/x.go", "nowire", "rpc_wire", "", 1])
        lines[0].update(rows=len(lines) - 1, committed_at=lines[0]["committed_at"] + 1)
        self.store.put(lines[0], gzip.compress("".join(json.dumps(v) + "\n" for v in lines).encode()))
        self.publish(self.bundle("cart", {"run.py": CART, "two.py": CART}))
        report = self.hub.sync(self.store, self.graph)
        self.assertEqual(report["applied"], ["cart"])
        self.assertEqual(list(report["rejected"]), ["orders"])
        self.assertEqual(self.callers(), ["cart"])
        self.assertEqual(self.query("index_status")["stale_repositories"], ["orders"])
        self.publish(self.bundle("orders", {"api.py": ORDERS + "x = 1\n"}))
        self.assertEqual(self.hub.sync(self.store, self.graph)["rejected"], {})

    def test_refuses_unrelated_files(self):
        other = self.home / "other.sqlite"
        with closing(sqlite3.connect(other)) as db:
            engine.index(db, self.root)
        other.chmod(0o600)
        plain = self.home / "plain"
        plain.write_text("")
        plain.chmod(0o600)
        for path in (other, plain):
            with self.assertRaises(PermissionError):
                self.hub.sync(self.store, path)

    def call(self, path, body, headers=(), method="POST"):
        target = os.environ.get("DEPVOYAGE_TEST_POSTGRES") or self.home / "store.sqlite"
        app = self.hub.Application(target, self.policy)
        sent = []

        async def receive():
            return {"type": "http.request", "body": body}

        async def send(event):
            sent.append(event)

        scope = {
            "type": "http",
            "path": path,
            "method": method,
            "headers": [(k.encode(), v.encode()) for k, v in dict(headers).items()],
        }
        asyncio.run(app(scope, receive, send))
        return sent[0]["status"], json.loads(sent[1]["body"] or b"null")

    def test_http_ingest_and_webhooks(self):
        payload = self.bundle("orders", {"api.py": ORDERS})
        sealed = self.hub.seal(payload, "ci", self.hub.private_key(self.key))
        self.assertEqual(self.call("/v1/bundles", sealed)[1]["status"], "published")
        self.assertEqual(self.call("/v1/bundles", sealed[:-1] + b"x")[0], 403)
        self.assertEqual(self.call("/v1/bundles", b"", method="GET")[0], 405)
        self.assertEqual(self.call("/other", b"")[0], 404)
        self.assertEqual(self.call("/healthz", b"", method="GET")[0], 200)
        secret = self.home / "secret"
        secret.write_text("s" * 32)
        secret.chmod(0o600)
        settings = {"secret_file": str(secret), "organizations": ["shop"]}
        self.assertEqual(self.call("/v1/webhooks/github", b"{}")[0], 403)
        self.set_policy(github=settings, gitlab=settings)

        def event(**changes):
            body = {
                "ref": "refs/heads/main",
                "after": "d" * 40,
                "repository": {"full_name": "shop/orders", "default_branch": "main"},
                "head_commit": {"timestamp": "2030-01-01T00:00:00Z"},
            }
            body.update(changes)
            data = json.dumps(body).encode()
            digest = hmac.new(b"s" * 32, data, hashlib.sha256).hexdigest()
            return data, {"X-Hub-Signature-256": "sha256=" + digest, "X-GitHub-Event": "push"}

        self.assertEqual(self.call("/v1/webhooks/github", *event())[1], {"status": "pending"})
        for change in (
            {"ref": "refs/heads/topic"},
            {"repository": {"full_name": "other/orders", "default_branch": "main"}},
            {"after": "0" * 40},
        ):
            self.assertEqual(
                self.call("/v1/webhooks/github", *event(**change))[1], {"status": "ignored"}, change
            )
        data, headers = event()
        self.assertEqual(self.call("/v1/webhooks/github", data + b" ", headers)[0], 403)
        body = json.dumps(
            {
                "object_kind": "push",
                "ref": "refs/heads/main",
                "checkout_sha": "e" * 40,
                "project": {"path_with_namespace": "shop/orders", "default_branch": "main"},
            }
        ).encode()
        self.assertEqual(
            self.call("/v1/webhooks/gitlab", body, {"X-Gitlab-Token": "s" * 32})[1], {"status": "pending"}
        )
        self.assertEqual(self.call("/v1/webhooks/gitlab", body, {"X-Gitlab-Token": "wrong"})[0], 403)

    def test_pull_request_report(self):
        self.publish(self.bundle("orders", {"api.py": ORDERS}))
        self.publish(self.bundle("cart", {"run.py": CART, "CODEOWNERS": "* @shop/cart\n"}))
        self.hub.sync(self.store, self.graph)

        def snapshot(name, source):
            workspace = self.home / name
            self.write({"orders/api.py": source}, workspace)
            commit(workspace / "orders", 1_700_000_000)
            path = self.home / (name + ".sqlite")
            with closing(sqlite3.connect(path)) as db:
                engine.index(db, workspace, True)
            return path

        base = snapshot("base", ORDERS)
        # The helper has no contract itself. Its caller serves the route.
        head = snapshot("head", ORDERS.replace("return 1", "return 2"))
        gone = snapshot("gone", ORDERS.replace('"/orders"', '"/v2/orders"'))
        unrelated = snapshot("unrelated", ORDERS + "def alone(): pass\n")
        with closing(sqlite3.connect(self.graph)) as shared:

            def run(**query):
                return graph.run(shared, "impact_summary", **query)

            def report(target):
                with closing(sqlite3.connect(base)) as one, closing(sqlite3.connect(target)) as two:
                    return pr_report.build(one, two, run)

            result = report(head)
            self.assertEqual([s["service"] for s in result["services"]], ["cart"])
            self.assertEqual(result["teams"], ["team:shop/cart"])
            removed = report(gone)
            self.assertIn("removed_route", {c["category"] for c in removed["candidates"]})
            self.assertEqual([s["service"] for s in removed["services"]], ["cart"])
            self.assertEqual(report(base)["services"], [])
            self.assertEqual(report(unrelated)["changed_files"], 1)
        empty = self.home / "empty.sqlite"
        self.hub.prepare(empty)

        def gate(path):
            args = ["depvoyage-pr", str(base), str(head), "--graph", str(path), "--gate"]
            with patch.object(sys, "argv", args), redirect_stdout(io.StringIO()):
                return pr_report.main()

        self.assertEqual(gate(self.graph), 0)
        self.assertEqual(gate(empty), 2)
        with closing(sqlite3.connect(self.graph)) as db, db:
            db.execute("INSERT INTO files VALUES('elsewhere/bad.py','','SyntaxError')")
        self.assertEqual(gate(self.graph), 2)
        with closing(sqlite3.connect(self.graph)) as db, db:
            db.execute("DELETE FROM files WHERE path='elsewhere/bad.py'")
        with closing(sqlite3.connect(self.graph)) as db, db:
            db.execute("INSERT INTO files VALUES('orders/bad.py','','SyntaxError')")
        self.assertEqual(gate(self.graph), 2)
        body = pr_report.markdown(removed)
        self.assertTrue(body.startswith(pr_report.MARKER))
        self.assertIn("| `cart` | `shop/cart` | direct | `cart/run.py:2` |", body)
        hostile = dict(
            removed, services=[dict(removed["services"][0], service="a`|<b>\n@all", owners=[])], unowned=["a"]
        )
        self.assertIn("| `a <b> @all` | No owner found |", pr_report.markdown(hostile))
        calls = []

        def api(url, method, path, payload, headers):
            calls.append((method, path))
            return existing if method == "GET" else None

        existing = [{"id": 1, "body": pr_report.MARKER, "user": {"type": "User"}}]
        self.assertEqual(pr_report.post("https://x", "shop/orders", 3, body, "t", api), "created")
        existing.append({"id": 2, "body": pr_report.MARKER + "\nold", "user": {"type": "Bot"}})
        self.assertEqual(pr_report.post("https://x", "shop/orders", 3, body, "t", api), "updated")
        self.assertEqual(calls[-1], ("PATCH", "/repos/shop/orders/issues/comments/2"))
        for url in ("http://hub.example/mcp", "https://user:pw@hub.example"):
            with self.assertRaises(ValueError):
                pr_report.request(url, "POST", "")


class Redaction(unittest.TestCase):
    def test_configuration_secrets(self):
        hidden = [
            ("a.yml", "db:\n  password: s3cret\n  user: app"),
            ("a.yml", "env:\n  - name: DB_PASSWORD\n    value: s3cret"),
            ("a.yml", "private-key: |\n  s3cret\n  s3cret\nnext: 1"),
            ("a.yml", "kind: Secret\ndata:\n  x: s3cret"),
            ("a.yml", "url: postgres://app:s3cret@db/x"),
            ("a.yml", 'x: {"apiKey": "s3cret", "b": 1}'),
            ("a.properties", "stripe.api-key=s3cret"),
            ("a.json", '{"client_secret": "s3cret"}'),
            ("a.xml", "<a><dbPassword>s3cret</dbPassword></a>"),
            ("a.sql", "CREATE USER x IDENTIFIED BY 's3cret';"),
            ("a.toml", 'token = "s3cret"'),
        ]
        for path, source in hidden:
            result = context.redact(path, source)
            self.assertNotIn("s3cret", result, source)
            self.assertEqual(result.count("\n"), source.count("\n"))
        for path, source in (
            ("a.yml", "topic: order.created\nauthor: ada"),
            ("a.yml", "password: ${DB_PASSWORD}"),
            ("a.py", 'password = "in code"'),
        ):
            self.assertEqual(context.redact(path, source), source)


class Access(Workspace):
    def test_nested_grants(self):
        self.index(
            {
                "mono/services/orders/api.py": ORDERS,
                "mono/services/orders-admin/api.py": ORDERS,
                "mono/services/cart/run.py": CART,
                "other/a.py": CART,
            }
        )
        self.db.commit()
        copy = self.home / "copy.sqlite"
        with closing(sqlite3.connect(copy)) as target:
            self.db.backup(target)

        def visible(*folders):
            with closing(sqlite3.connect(copy)) as db:
                graph.restrict(db, list(folders))
                return [p for (p,) in db.execute("SELECT path FROM files ORDER BY path")]

        self.assertEqual(visible("mono/services/orders"), ["mono/services/orders/api.py"])
        self.assertEqual(visible("mono/services/cart", "other"), ["mono/services/cart/run.py", "other/a.py"])
        self.assertEqual(len(visible("mono")), 3)
        for bad in ("mono/../other", "/mono", "mono/", "mono//x", "."):
            with self.assertRaises(ValueError, msg=bad):
                visible(bad)
            with self.assertRaises(PermissionError, msg=bad):
                gateway.validated([bad])
        self.assertEqual(gateway.narrow(["mono", "a"], ["mono/x", "b"]), ["mono/x"])
        self.assertEqual(gateway.narrow(["mono/x"], ["mono", "mono/xy"]), ["mono/x"])

    def test_audit_is_durable_and_exported_once(self):
        from concurrent.futures import ThreadPoolExecutor

        log = self.home / "requests.audit.jsonl"
        request = {"method": "tools/call", "params": {"name": "index_status"}}
        with patch.object(gateway, "AUDIT_BYTES", 4000), ThreadPoolExecutor(16) as pool:
            list(pool.map(lambda i: gateway.audit(log, i, request, "ok", 0.1), range(200)))
        rows = []
        cursor = self.home / "cursor"
        self.assertEqual(audit_export.export(log, cursor, rows.append), 200)
        self.assertEqual(sorted(json.loads(row)["uid"] for row in rows), list(range(200)))
        self.assertEqual(audit_export.export(log, cursor, rows.append), 0)
        gateway.audit(log, 7, request, "denied", 0.1, {"reason": "a=b"})
        self.assertEqual(audit_export.export(log, cursor, rows.append, "cef"), 1)
        self.assertTrue(rows[-1].startswith("CEF:0|DepVoyage|"))
        self.assertIn("reason=a\\=b", rows[-1])
        with patch("depvoyage.gateway.os.fsync", side_effect=OSError), self.assertRaises(OSError):
            gateway.audit(log, 8, request, "ok", 0.1)

    def test_metrics_have_bounded_labels(self):
        path = self.home / "m.sqlite"
        with closing(sqlite3.connect(path)) as db:
            engine.index(db, self.root)
        metrics.record("index_status", "ok", 0.02)
        body = metrics.render(path)
        self.assertIn('depvoyage_requests_total{tool="index_status",outcome="ok"}', body)
        self.assertIn("depvoyage_index_up 1", body)
        self.assertIn("depvoyage_index_up 0", metrics.render(self.home / "missing"))

    @unittest.skipUnless(SECURE, "Install requirements/identity.txt")
    def test_groups_and_token_profiles(self):
        import jwt
        from cryptography.hazmat.primitives.asymmetric import rsa

        from depvoyage import identity, jwks

        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        public["kid"] = "one"
        policy = {
            "issuer": "https://id.example",
            "audience": "api",
            "subjects": {"blocked": []},
            "groups": {
                "claim": "groups",
                "grants": {
                    "cart": ["cart"],
                    "pay": ["pay"],
                    "audit": {"folders": ["logs"], "tools": ["index_status"]},
                },
            },
            "token": {"typ": ["JWT"], "scope_claim": "scp", "client_claim": "azp", "id_claim": "uti"},
            "jwks": {"keys": [public]},
        }

        def token(**claims):
            now = int(time.time())
            body = dict(iss="https://id.example", aud="api", sub="ada", iat=now, exp=now + 60)
            body.update(scp="depvoyage:read", azp="app", uti="1", **claims)
            return jwt.encode(body, key, algorithm="RS256", headers={"kid": "one"})

        self.assertEqual(
            identity.folders_for_token(policy, token(groups=["cart", "pay", "x"])), ["cart", "pay"]
        )
        self.assertEqual(
            identity.folders_for_token(policy, token(groups=["cart", "audit"])),
            {"folders": ["cart", "logs"], "tools": ["index_status"]},
        )
        for claims in ({}, {"groups": "cart"}, {"groups": ["x"]}):
            with self.assertRaises(PermissionError, msg=claims):
                identity.folders_for_token(policy, token(**claims))
        default = {k: v for k, v in policy.items() if k != "token"}
        with self.assertRaises(PermissionError):
            identity.folders_for_token(default, token(groups=["cart"]))
        # Key refresh replaces keys, keeps grants and refuses an unusable set.
        path = self.home / "issuer.json"
        path.write_text(json.dumps(policy))
        path.chmod(0o600)
        other = dict(public, kid="two", x5c=["ignored"])
        self.assertTrue(jwks.refresh(path, json.dumps({"keys": [public, other]})))
        saved = json.loads(path.read_text())
        self.assertEqual([k["kid"] for k in saved["jwks"]["keys"]], ["one", "two"])
        self.assertEqual(saved["groups"], policy["groups"])
        self.assertFalse(jwks.refresh(path, json.dumps({"keys": [public, other]})))
        for bad in ({"keys": []}, {"keys": [public, public]}, {"keys": [dict(public, d="x")]}):
            with self.assertRaises(ValueError):
                jwks.refresh(path, json.dumps(bad))
        self.assertEqual(json.loads(path.read_text()), saved)
        with self.assertRaises(ValueError):
            jwks.fetch("http://id.example/keys")
        # A mounted source supplies grants. Fetched keys survive an outage.
        source, target = self.home / "source.json", self.home / "private.json"
        source.write_text(json.dumps(policy))
        source.chmod(0o644)
        self.assertTrue(jwks.compose(source, target, json.dumps({"keys": [other]}), keep=True))
        self.assertEqual(target.stat().st_mode & 0o777, 0o600)
        source.write_text(json.dumps(dict(policy, groups={"claim": "groups", "grants": {}})))
        self.assertTrue(jwks.compose(source, target, None, keep=True))
        saved = json.loads(target.read_text())
        self.assertEqual((saved["groups"]["grants"], saved["jwks"]["keys"][0]["kid"]), ({}, "two"))
        self.assertFalse(jwks.compose(source, target, None, keep=True))
        self.assertTrue(jwks.compose(source, target))
        self.assertEqual(json.loads(target.read_text())["jwks"]["keys"][0]["kid"], "one")
        source.chmod(0o666)
        with self.assertRaises(PermissionError):
            jwks.compose(source, target)

    @unittest.skipUnless(SECURE, "Install requirements/identity.txt")
    def test_token_grants_only_needs_a_token(self):
        database = self.home / "g.sqlite"
        with closing(sqlite3.connect(database)) as db:
            engine.index(db, self.root)
        database.chmod(0o600)
        request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "index_status"}}
        reply = gateway.authorized(database, None, self.home / "a.jsonl", os.getuid(), request)
        self.assertEqual(reply["error"]["message"], "Access denied")


class Checkouts(Workspace):
    def test_clone_and_fetch(self):
        origin = self.home / "origin"
        origin.mkdir()
        (origin / "a.py").write_text("x = 1\n")
        commit(origin, 1_700_000_000)
        listing = self.home / "repos.json"
        rows = [
            {"name": "good", "url": origin.as_uri()},
            {"name": "gone", "url": (self.home / "none").as_uri()},
        ]
        listing.write_text(json.dumps(rows))
        root = self.home / "clones"
        with self.assertRaises(ValueError):
            checkouts.sync(listing, root)
        self.assertEqual(
            checkouts.sync(listing, root, allow_local=True), {"good": "cloned", "gone": "failed: git command"}
        )
        self.assertEqual(checkouts.sync(listing, root, allow_local=True)["good"], "current")
        (origin / "b.py").write_text("y = 1\n")
        head = commit(origin, 1_700_000_100)
        self.assertEqual(checkouts.sync(listing, root, allow_local=True)["good"], "updated")
        engine.index(self.db, root, True)
        self.assertEqual(self.db.execute("SELECT head FROM revisions").fetchall(), [(head,)])
        self.assertEqual(self.db.execute("SELECT count(*) FROM files").fetchone(), (2,))
        for url in ("ext::sh -c x", "https://token@host/x", "--upload-pack=x"):
            listing.write_text(json.dumps([{"name": "x", "url": url}]))
            with self.assertRaises(ValueError, msg=url):
                checkouts.sync(listing, root, allow_local=True)


if __name__ == "__main__":
    unittest.main()
