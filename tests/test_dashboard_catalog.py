import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import dashboard_catalog as catalog
from depvoyage import engine


class DashboardCatalogTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, path, text):
        file = self.root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_text(text)

    def names(self, kind="exposed", **args):
        return [row["name"] for row in catalog.browse(self.db, kind, **args)["items"]]

    def test_topic_cluster_and_unresolved_filters(self):
        self.write("depvoyage.services.json", json.dumps({"services": [
            dict(name=name, path=name, kafka_cluster="shared", environment=name, owner="team:ops")
            for name in ("shop", "billing")
        ]}))
        for name in ("shop", "billing"):
            self.write(name+"/run.py", 'def emit(): broker.publish({}, topic="created")\n')
        engine.index(self.db, self.root)
        self.assertEqual(self.names("topics"), ["shared/created", "shared/created"])
        self.assertEqual(self.names("topics",query="shop ops Python"), ["shared/created"])
        self.db.execute("INSERT INTO edges(path,line,src,rel,dst) VALUES('shop/run.py',1,'fn','calls_get','config:shop')")
        self.assertEqual(self.names("outbound",unresolved=True), ["Config · shop"])
        self.assertEqual(self.names("topics",unresolved=True), [])

    def test_split_categories_and_hide_test_files(self):
        self.write(
            "orders/main.py",
            """
@app.get("/orders")
def orders(): pass

def submit():
    requests.post("https://carrier.example/tasks")
    broker.publish({}, topic="order.placed")
""",
        )
        self.write(
            "shipping/listener.py",
            """
@broker.subscriber("order.placed")
def ship(event): pass
""",
        )
        self.write(
            "orders/tests/test_api.py",
            """
@app.get("/test-only")
def mock(): pass

def test_orders():
    requests.post("https://mock.example/orders")
""",
        )
        self.write(
            "orders/order.proto",
            """
syntax = "proto3";
package shop;
message Order {
  string id = 1;
}
service Orders {
  rpc Place (Order) returns (Order);
}
""",
        )
        self.write(
            "orders/order.avsc",
            json.dumps(
                {"type": "record", "name": "OrderPlaced", "fields": [{"name": "id", "type": "string"}]}
            ),
        )
        engine.index(self.db, self.root, code=True)
        self.assertEqual(self.names(), ["/orders"])
        self.assertEqual(self.names(method="POST"), [])
        self.assertEqual(self.names(tests=True), ["/orders", "/test-only"])
        self.assertEqual(self.names("outbound"), ["https://carrier.example/tasks"])
        tests = catalog.browse(self.db, "outbound", tests=True, query="POST test_api")
        self.assertEqual(tests["total"], 1)
        self.assertTrue(tests["items"][0]["evidence"][0]["test"])
        (topic,) = catalog.browse(self.db, "topics")["items"]
        self.assertEqual(topic["name"], "order.placed")
        self.assertEqual([e["role"] for e in topic["evidence"]], ["Publisher", "Consumer"])
        self.assertTrue(all(e["digest"] and e["line"] > 0 for e in topic["evidence"]))
        self.assertEqual(catalog.browse(self.db, "topics")["scope_label"], "Source folder")
        (consumer,) = catalog.browse(self.db, "topics", scope="shipping")["items"]
        self.assertEqual([e["role"] for e in consumer["evidence"]], ["Consumer"])
        self.assertEqual(self.names("rpc"), ["shop.Orders/Place"])
        self.assertEqual(self.names("schemas"), ["OrderPlaced", "Order"])

    def test_checkout_scope_and_pagination(self):
        for folder in ("api", "api/nested", "billing"):
            (self.root / folder / ".git").mkdir(parents=True)
            self.write(folder + "/main.py", '@app.get("/same")\ndef same(): pass\n')
        self.write("loose.py", '@app.get("/loose")\ndef loose(): pass\n')
        self.write(
            "api/routes.py",
            "\n".join(f'@app.get("/route-{n:02d}")\ndef route_{n}(): pass\n' for n in range(30)),
        )
        engine.index(self.db, self.root)
        page = catalog.browse(self.db, scope="api")
        self.assertEqual(page["scope_label"], "Repository")
        self.assertEqual(page["total"], 31)
        self.assertEqual(page["next_offset"], 25)
        self.assertEqual(len(page["items"]), 25)
        self.assertEqual(self.names(scope="api", offset=25)[-1], "/same")
        self.assertEqual(self.names(scope="api/nested"), ["/same"])
        self.assertEqual(self.names(scope=""), ["/loose"])
        matches = catalog.browse(self.db, query="/same")["items"]
        self.assertEqual(len(matches), 3)
        self.assertEqual({r["evidence"][0]["scope"] for r in matches}, {"api", "api/nested", "billing"})

    def test_single_checkout_and_derived_edges(self):
        (self.root / ".git").mkdir()
        self.write("src/app.py", '@app.get("/orders")\ndef orders(): pass\n')
        self.write("src/client.py", 'requests.get("https://orders.example/orders")\n')
        self.write("src/SmokeProbe.java", "class SmokeProbe {}")
        self.write("src/test/java/Fixture.java", "class Fixture {}")
        engine.index(self.db, self.root)
        self.db.executemany(
            "INSERT INTO edges VALUES(?,?,?,?,?)",
            [
                (
                    "src/app.py",
                    "http:GET https://orders.example/orders",
                    "http_handler",
                    "python:src/app.py.orders",
                    1,
                ),
                (
                    "src/client.py",
                    "python:src/client.py",
                    "http_client",
                    "http:GET https://orders.example/orders",
                    1,
                ),
                ("src/SmokeProbe.java", "java:SmokeProbe", "handles", "route:GET /smoke", 1),
                ("src/test/java/Fixture.java", "java:Fixture", "handles", "route:GET /fixture", 1),
            ],
        )
        self.db.execute(
            "INSERT INTO bindings VALUES(?,?,?,?,?)",
            ("src/SmokeProbe.java", "java:SmokeProbe.probe", "java_test", "Test", 1),
        )
        self.assertEqual(self.names(scope="."), ["/orders"])
        self.assertCountEqual(self.names(scope=".", tests=True), ["/orders", "/smoke", "/fixture"])
        (evidence,) = catalog.browse(self.db, "outbound")["items"][0]["evidence"]
        self.assertEqual(evidence["path"], "src/client.py")
        self.assertEqual(catalog.browse(self.db)["items"][0]["total"], 1)

    def test_citation_limit_and_search(self):
        self.write(
            "events.py",
            "\n".join(f'def send{i}():\n    broker.publish({{}}, topic="order.placed")\n' for i in range(30)),
        )
        engine.index(self.db, self.root)
        (topic,) = catalog.browse(self.db, "topics")["items"]
        self.assertEqual(topic["total"], 30)
        self.assertEqual(len(topic["evidence"]), catalog.CITATIONS)
        (found,) = catalog.browse(self.db, "topics", query="order.placed SEND29")["items"]
        self.assertEqual(found["total"], 1)
        self.assertEqual(found["evidence"][0]["line"], 89)
