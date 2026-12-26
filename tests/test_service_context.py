"""Check scoped service identities and the separation of HTTP, messaging and database traffic."""

import json

from depvoyage import graph, sync
from depvoyage.extractors import extract
from depvoyage.import_traces import observations
from tests.test_enterprise import Workspace
from tests.test_messaging_context import attrs, batch


def sql_span(op, at, kind=3, **extra):
    fields = {
        "db.system.name": "postgresql",
        "db.namespace": "shop",
        "db.operation.name": op,
        "db.collection.name": "sales.orders",
        "db.query.text": "SELECT * FROM private_table WHERE key = 'secret'",
        "db.query.parameter.0": "secret",
    }
    return dict(kind=kind, startTimeUnixNano=str(at * 10**9), attributes=attrs({**fields, **extra}))


def registry(**extra):
    return {"services": [dict(name="cart", path=".", **extra)]}


class ServiceContext(Workspace):
    def reconcile(self, node):
        return graph.run(
            self.db, "reconcile", node=node, environment="qa", max_age_seconds=5, as_of="1970-01-01T00:01:45Z"
        )

    def test_sql_never_infers_an_operation_or_table_from_statement_text(self):
        export = batch(sql_span("select", 100), sql_span("DELETE", 103, kind="SPAN_KIND_CLIENT"))
        self.assertFalse(list(observations(export, "qa")))
        with self.assertRaises(ValueError):
            list(observations(export, "qa", sql_database="../shared"))
        events = list(observations(export, "qa", sql_database="shop"))
        self.assertEqual([e["relation"] for e in events], ["observed_read", "observed_write"])
        self.assertNotIn("secret", str(events))
        self.assertNotIn("private_table", str(events))
        for change in (
            {"target": "table:orders"},
            {"target": "table:~cart/orders"},
            {"target": "table:shop/a/b"},
            {"target": "table:shop/UPPER"},
            {"source": "python:a"},
            {"method": "POST"},
            {"db.query.text": "SELECT 1"},
            {"observed_at": "2026-01-01"},
        ):
            with self.assertRaises(ValueError):
                extract("a/facts.depvoyage.jsonl", json.dumps({**events[0], **change}))
        invalid = batch(
            sql_span("SELECT", 100, kind=2),
            sql_span("SELECT", 99, **{"db.collection.name": ""}),
            sql_span("SELECT", 98, **{"db.namespace": "another"}),
            sql_span("SELECT", 97, **{"db.name": "another"}),
            sql_span("SELECT", 96, **{"db.system.name": "mongodb"}),
            sql_span("SELECT", 95, **{"db.sql.table": "orders"}),
            sql_span("SELECT", 94, **{"db.operation": "UPDATE"}),
            sql_span("SELECT", 93, **{"messaging.system": "kafka"}),
            sql_span("SELECT", 92, **{"db.collection.name": "sales.orders, sales.cart"}),
            sql_span("SELECT *", 91),
            sql_span("CALL", 90),
        )
        self.assertFalse(list(observations(invalid, "qa", sql_database="shop")))

    def test_qualified_table_from_both_ends_and_on_refresh(self):
        streams = self.home / "traces"
        self.write(
            {
                "one.json": batch(sql_span("INSERT", 90), sql_span("SELECT", 100), sql_span("UPDATE", 200)),
                "two.json": batch(sql_span("MERGE", 92), sql_span("SELECT", 103)),
                "other.json": batch(sql_span("SELECT", 104), environment="prod"),
            },
            streams,
        )
        traces = sync.TraceDirectory(streams, "qa", 30, sql_database="shop")
        runtime = traces.snapshot(105).decode()
        self.assertNotIn("secret", runtime)
        self.assertEqual(len(runtime.splitlines()), 2)
        query = "SELECT * FROM sales.orders;\nUPDATE sales.orders SET status = 'done';"
        target = "table:shop/sales.orders"
        self.index(
            {
                "cart/depvoyage.services.json": registry(database="shop"),
                "cart/run.sql": query,
                "other/run.sql": query,
                "ops/traces.depvoyage.jsonl": runtime,
                "ops/grants.depvoyage.jsonl": "\n".join(
                    json.dumps(dict(source="service:cart", relation="declared_" + op, target=target))
                    for op in ("read", "write")
                ),
            }
        )
        for node in ("service:cart", target):
            result = self.reconcile(node)
            self.assertEqual(len(result["pairs"]), 2)
            for pair in result["pairs"]:
                self.assertEqual(pair["source"], "service:cart")
                self.assertEqual(pair["target"], target)
                self.assertEqual(pair["signals"], ["declared", "observed", "static"])
                status = {"read": "current", "write": "stale"}[pair["operation"]]
                self.assertEqual(pair["observation"]["status"], status)
                self.assertEqual(len(pair["citations"]), 3)
            code = [e for e in result["evidence"] if e["path"] == "cart/run.sql"]
            self.assertEqual({e["line"] for e in code}, {1, 2})
            self.assertEqual(code[0]["source"], "file:cart/run.sql")
            self.assertEqual(code[0]["service_site"]["path"], "cart/depvoyage.services.json")
            self.assertEqual(len(code[0]["service_site"]["digest"]), 64)
            self.assertNotIn("other/run.sql", str(result))
        hits = graph.run(self.db, "locate_code", query=target, task="auto")
        self.assertEqual(
            {m["path"] for m in hits["matches"]},
            {"cart/run.sql", "ops/traces.depvoyage.jsonl", "ops/grants.depvoyage.jsonl"},
        )
        self.assertFalse(
            graph.run(self.db, "locate_code", query="table:missing/sales.orders", task="auto")["matches"]
        )
        self.index({"cart/depvoyage.services.json": registry(database="archive")})
        self.assertTrue(
            all(pair["signals"] == ["declared", "observed"] for pair in self.reconcile(target)["pairs"])
        )
        graph.restrict(self.db, ["cart"])
        self.assertEqual(self.reconcile(target)["pairs"], [])
        pairs = self.reconcile("service:cart")["pairs"]
        self.assertEqual({p["interface"] for p in pairs}, {"table:archive/sales.orders"})
        self.assertTrue(all(p["signals"] == ["static"] for p in pairs))

    def test_registry_maps_python_clients_without_guessing_from_path(self):
        code = 'import requests\nrequests.get("https://shop.example/orders")\nbus.publish("created", event)\n'
        observed = batch(
            dict(
                kind=3,
                startTimeUnixNano=str(100 * 10**9),
                attributes=attrs({"http.request.method": "GET", "url.full": "https://shop.example/orders"}),
            )
        )
        records = [
            *observations(observed, "qa"),
            dict(source="service:cart", relation="declared_publish", target="topic:east/created"),
        ]
        self.index(
            {
                "cart/app.py": code,
                "cart/worker/app.py": code,
                "ops/catalog.depvoyage.jsonl": "\n".join(map(json.dumps, records)),
            }
        )
        self.assertNotIn("app.py", str(self.reconcile("service:cart")))
        self.index(
            {
                "cart/depvoyage.services.json": {
                    "services": [
                        dict(name="cart", path=".", kafka_cluster="east"),
                        dict(name="worker", path="worker", kafka_cluster="west"),
                    ]
                }
            }
        )
        result = self.reconcile("service:cart")
        self.assertEqual(
            {p["interface"]: p["signals"] for p in result["pairs"]},
            {
                "http:shop.example/orders": ["observed", "static"],
                "topic:east/created": ["declared", "static"],
            },
        )
        self.assertNotIn("worker/app.py", str(result))
        self.assertEqual(self.reconcile("topic:east/created")["pairs"][0]["signals"], ["declared", "static"])
        self.assertIn("worker/app.py", str(self.reconcile("service:worker")))
        graph.restrict(self.db, ["cart/worker"])
        self.assertEqual(self.reconcile("service:worker")["pairs"], [])
        self.assertNotIn("service_site", str(self.reconcile("topic:west/created")))

    def test_ambiguous_registry_does_not_grant_identity(self):
        self.index(
            {
                "depvoyage.services.json": {
                    "services": [{"name": "a", "path": "."}, {"name": "b", "path": "."}]
                },
                "app.py": 'bus.publish("created", event)',
            }
        )
        for name in ("a", "b"):
            self.assertFalse(self.reconcile("service:" + name)["pairs"])
        self.assertEqual(self.reconcile("topic:created")["pairs"][0]["source"], "python:app.py")
        self.index({"depvoyage.services.json": registry()})
        self.assertEqual(self.reconcile("service:cart")["pairs"][0]["interface"], "topic:created")
