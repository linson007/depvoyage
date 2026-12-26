"""A publisher and subscriber can share a service name and topic, but never an observation."""

import json
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path

from depvoyage import dashboard_views, engine, graph, sync
from depvoyage.extractors import extract
from depvoyage.import_traces import observations
from tests.test_hub import commit
from tests.test_service_links import installed


def attrs(fields):
    return [{"key": k, "value": {"stringValue": v}} for k, v in fields.items()]


def span(kind, at, operation=None, topic="orders.created", **extra):
    values = {"messaging.system.name": "kafka", "messaging.destination.name": topic}
    if operation:
        values["messaging.operation.type"] = operation
    return {
        "kind": kind,
        "startTimeUnixNano": str(at * 10**9),
        "attributes": attrs({**values, **extra}),
    }


def batch(*spans, environment="qa", service="cart"):
    fields = {"service.name": service}
    if environment:
        fields["deployment.environment.name"] = environment
    return {"resourceSpans": [{"resource": {"attributes": attrs(fields)}, "scopeSpans": [{"spans": spans}]}]}


class MessagingContext(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, path, data):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data)
        return path

    def test_import_and_sync_match_scoped_incident_and_dashboard(self):
        self.write("workspace/cart/app.py", 'bus.publish("orders.created", record)')
        now = int(time.time()) - 1
        commit(self.root / "workspace/cart", now)
        sql = dict(
            kind=3,
            startTimeUnixNano=str(now * 10**9),
            attributes=attrs(
                {
                    "db.system.name": "mysql",
                    "db.namespace": "shop",
                    "db.collection.name": "orders",
                    "db.operation.name": "SELECT",
                    "db.statement": "never retain this",
                }
            ),
        )
        trace = self.write("batches/a.json", json.dumps(batch(span(4, now), span(5, now), sql)))
        args = ["--environment", "qa", "--kafka-cluster", "east", "--sql-database", "shop"]
        output = subprocess.check_output(
            [sys.executable, "-m", "depvoyage.import_traces", trace, *args], text=True
        )
        expected = {r["relation"]: r for r in map(json.loads, output.splitlines())}
        self.assertEqual(set(expected), {"observed_publish", "observed_consume", "observed_read"})
        self.assertNotIn("never retain", output)
        path = self.root / "test.db"
        subprocess.check_output(
            [
                sys.executable,
                "-m",
                "depvoyage.sync",
                self.root / "workspace",
                "--db",
                path,
                "--once",
                "--traces",
                trace.parent,
                *args,
            ],
            text=True,
        )
        with closing(sqlite3.connect(path)) as db:
            found = graph.run(db, "locate_code", task="incident", query="service:cart")
            self.assertEqual(found["next_tool"], "reconcile")
            self.assertEqual({m["relation"] for m in found["matches"]}, set(expected))
            for fact in found["matches"]:
                self.assertEqual(fact["path"], engine.RUNTIME)
                self.assertEqual(fact["target"], expected[fact["relation"]]["target"])
                self.assertEqual(fact["environment"], "qa")
                view = dashboard_views.file_review(
                    db, engine.RUNTIME, line=fact["line"], digest=fact["digest"]
                )
                self.assertIsNone(view["source"])
                self.assertEqual(json.loads(view["manifest_excerpt"]), expected[fact["relation"]])
            with self.assertRaisesRegex(ValueError, "unavailable or changed"):
                dashboard_views.file_review(db, engine.RUNTIME, digest="0" * 64)
            graph.restrict(db, ["cart"])
            with self.assertRaisesRegex(ValueError, "unavailable or changed"):
                dashboard_views.file_review(db, engine.RUNTIME)
            self.assertFalse(graph.run(db, "locate_code", task="incident", query="service:cart")["matches"])

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_java", "yaml"), "Java and YAML")
    def test_configured_interfaces_keep_both_citations(self):
        app = "cart/src/main/resources/application.yml"
        source = "cart/src/main/java/Client.java"
        settings = self.write(app, "spring.application.name: cart\norders.topic: orders.created\n")
        self.write(
            source,
            """class Client {
            @Value("${orders.topic}") String topic;
            KafkaTemplate<String, String> events;
            void send(){events.send(topic, "1");}
            @KafkaListener(topics="${orders.topic}") void handle(String data) {}
        }""",
        )
        rows = list(observations(batch(span(4, 101), span(5, 100)), "qa", kafka_cluster=""))
        self.write("ops/runtime.depvoyage.jsonl", "\n".join(map(json.dumps, rows)))
        topic = "topic:orders.created"
        self.assertFalse(engine.index(self.db, self.root)["errors"])
        from depvoyage import context

        removal = dict(category="removed_subscription", target=topic)
        self.assertIn(source, str(context.review_neighbors(self.db, removal)))
        for node in (topic, "service:cart"):
            result = graph.run(self.db, "reconcile", node=node)
            pairs = [r for r in result["pairs"] if "operation" in r]
            self.assertEqual(len(pairs), 2)
            for pair in pairs:
                self.assertEqual(pair["signals"], ["observed", "static"])
                code = [
                    result["evidence"][i]
                    for i in pair["citations"]
                    if result["evidence"][i]["path"] == source
                ]
                self.assertEqual(code[0]["resolved_target"], topic)
                self.assertEqual([(s["path"], s["line"]) for s in code[0]["configuration"]], [(app, 2)])
        for kind in ("consumers", "publishers"):
            matches = graph.run(self.db, "locate_code", query=topic, kind=kind, mode="native")["matches"]
            (match,) = [m for m in matches if m["path"] == source]
            self.assertEqual(match["evidence"][0]["resolved_target"], topic)
        settings.write_text("spring.application.name: cart\norders.topic: orders.updated\n")
        engine.index(self.db, self.root)
        refs = graph.run(self.db, "references", node=topic, kind="consumers")
        self.assertNotIn(source, str(refs))
        self.assertIn(
            source, str(graph.run(self.db, "references", node="topic:orders.updated", kind="consumers"))
        )
        graph.restrict(self.db, ["cart/src/main/java"])
        self.assertFalse(graph.run(self.db, "references", node="topic:orders.updated")["evidence"])
        self.assertFalse(
            context.review_neighbors(self.db, dict(removal, target="topic:orders.updated"))["locations"]
        )

    def test_opt_in_and_minimal_fields(self):
        old = span(4, 1)
        old["attributes"] = attrs({"messaging.system": "kafka", "messaging.destination": "old"})
        data = batch(
            old,
            span("SPAN_KIND_PRODUCER", 2, "send", **{"messaging.kafka.message.key": "secret"}),
            span(3, 3, "send", **{"messaging.message.body": "secret"}),
            span(5, 4, "process"),
            span("SPAN_KIND_CONSUMER", 5),
            span(3, 6, "receive"),
        )
        self.assertEqual(list(observations(data, "qa")), [])
        self.assertEqual(list(observations(data, "prod", kafka_cluster="")), [])
        rows = list(observations(data, "qa", kafka_cluster="east"))
        self.assertNotIn("secret", str(rows))
        self.assertEqual(
            {(r["relation"], r["target"], r["observed_at"]) for r in rows},
            {
                ("observed_publish", "topic:east/old", "1970-01-01T00:00:01+00:00"),
                ("observed_publish", "topic:east/orders.created", "1970-01-01T00:00:03+00:00"),
                ("observed_consume", "topic:east/orders.created", "1970-01-01T00:00:06+00:00"),
            },
        )
        self.assertEqual(
            extract("trace.depvoyage.jsonl", "\n".join(map(json.dumps, rows))),
            [("service:cart", r["relation"], r["target"], i) for i, r in enumerate(rows, 1)],
        )
        for changes in (
            {"target": "url:https://example.org"},
            {"method": "POST"},
            {"source": "x:y"},
            {"target": "topic:bad/key/name"},
            {"observed_at": "1970-01-01"},
        ):
            with self.assertRaises(ValueError):
                extract("trace.depvoyage.jsonl", json.dumps({**rows[0], **changes}))

    def test_ambiguous_or_unsupported_traffic(self):
        data = batch(
            span(3, 1),
            span(4, 2, "create"),
            span(5, 3, "settle"),
            span(2, 4, "send"),
            span(4, 5, "process"),
            span(5, 6, "send"),
            span(4, 7, topic="bad/secret"),
            span(5, 8, topic=".."),
            span(4, 9, topic="a" * 250),
            span(4, 10, **{"messaging.system.name": "rabbitmq"}),
            span(4, 11, **{"messaging.system": "rabbitmq"}),
            span(4, 12, **{"messaging.destination": "other"}),
        )
        self.assertEqual(list(observations(data, "qa", kafka_cluster="")), [])
        with self.assertRaises(ValueError):
            list(observations(data, "qa", kafka_cluster="../shared"))

    def test_window_across_batches_and_expiry(self):
        with self.assertRaisesRegex(ValueError, "cluster"):
            sync.TraceDirectory(self.root, "qa", 10, kafka_cluster="../shared")
        self.write("a.json", json.dumps(batch(span(4, 100), span(5, 104), span(5, 200))))
        other = self.write("b.json", json.dumps(batch(span(4, 102))))
        self.write("c.json", json.dumps(batch(span(4, 105), environment=None)))
        self.write("d.json", json.dumps(batch(span(4, 105), environment="prod")))
        traces = sync.TraceDirectory(self.root, "qa", 10, kafka_cluster="")

        def active(now):
            return {
                r["relation"]: r["observed_at"] for r in map(json.loads, traces.snapshot(now).splitlines())
            }

        self.assertEqual(
            active(105),
            {
                "observed_publish": "1970-01-01T00:01:42+00:00",
                "observed_consume": "1970-01-01T00:01:44+00:00",
            },
        )
        other.unlink()
        self.assertEqual(set(active(111)), {"observed_consume"})
        self.assertFalse(active(115))
        self.assertEqual(set(active(201)), {"observed_consume"})

    @unittest.skipUnless(installed("tree_sitter", "tree_sitter_java", "yaml"), "Java and YAML")
    def test_two_directions_three_signals_and_grants(self):
        self.write("cart/src/main/resources/application.yml", "spring.application.name: cart")
        self.write(
            "cart/src/main/java/Client.java",
            """class Client {
            KafkaTemplate<String,String> events;
            void send() { events.send("orders.created", "1"); }
            @KafkaListener(topics="orders.created") void accept(String event) {}
        }""",
        )
        self.write(
            "cart/depvoyage.services.json",
            json.dumps({"services": [{"path": ".", "name": "cart", "kafka_cluster": "east"}]}),
        )
        self.write("other/f.py", 'producer.send("east")')
        rows = list(observations(batch(span(4, 101), span(5, 90)), "qa", kafka_cluster="east"))
        rows += list(observations(batch(span(5, 100)), "qa", kafka_cluster="west"))
        self.write("ops/runtime.depvoyage.jsonl", "\n".join(map(json.dumps, rows)))
        self.write(
            "cart/catalog.depvoyage.jsonl",
            "\n".join(
                json.dumps(dict(source="service:cart", relation=rel, target="topic:east/orders.created"))
                for rel in ("declared_publish", "declared_consume")
            ),
        )
        self.assertFalse(engine.index(self.db, self.root)["errors"])
        for node in ("service:cart", "topic:east/orders.created"):
            result = graph.run(
                self.db,
                "reconcile",
                node=node,
                environment="qa",
                max_age_seconds=5,
                as_of="1970-01-01T00:01:45Z",
            )
            pairs = [r for r in result["pairs"] if r["interface"] == "topic:east/orders.created"]
            self.assertEqual(len(pairs), 2)
            self.assertEqual(
                {p["operation"]: p["observation"]["status"] for p in pairs},
                {"publish": "current", "consume": "stale"},
            )
            for p in pairs:
                self.assertEqual(p["signals"], ["declared", "observed", "static"])
                self.assertEqual(len(p["citations"]), 3)
                self.assertEqual(p["source"] == "service:cart", p["operation"] == "publish")
        from depvoyage import dashboard_catalog

        observed = dashboard_catalog.browse(
            self.db, "topics", query="east qa", filters={"role": "Observed consumer"}
        )
        self.assertEqual(observed["total"], 1)
        self.assertEqual(observed["items"][0]["section"], "Cluster east · qa")
        self.assertEqual(observed["items"][0]["evidence"][0]["service"], "cart")
        self.assertNotIn(
            "untrusted_excerpt", str(graph.run(self.db, "locate_code", query="service:cart", task="auto"))
        )
        for kind in ("publishers", "consumers"):
            found = graph.run(self.db, "locate_code", query="topic:east/orders.created", kind=kind)
            self.assertIn("cart/src/main/java/Client.java", {m["path"] for m in found["matches"]})
            self.assertNotIn("other/f.py", str(found))
        graph.restrict(self.db, ["cart"])
        scoped = graph.run(self.db, "reconcile", node="service:cart")
        self.assertNotIn("ops/runtime", str(scoped))
        self.assertNotIn("west", str(scoped))
        self.assertFalse(any(r["last_seen"] for r in scoped["pairs"]))
        self.assertEqual(
            dashboard_catalog.browse(self.db, "topics", filters={"role": "Observed consumer"})["total"], 0
        )
