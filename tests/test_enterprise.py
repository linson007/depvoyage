"""Service identity, precision, impact totals and partial publication."""

import json
import sqlite3
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from depvoyage import dashboard_views, engine, graph, impact_gate, publish_index, services
from benchmarks import benchmark_agent
from depvoyage.extractors import extract
from tests.test_service_links import installed

JAVA = "src/main/java/"
GRAMMARS = installed("tree_sitter", "tree_sitter_java", "tree_sitter_typescript", "tree_sitter_go", "yaml")


def controller(route, name="C"):
    return f'@RestController class {name} {{ @GetMapping("{route}") String get() {{ return ""; }} }}'


def client(expression, fields=""):
    return (
        "class A { RestTemplate restTemplate; "
        + fields
        + " String call(String id) { return restTemplate.getForObject("
        + expression
        + ", String.class); } }"
    )


class Workspace(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.home = Path(temp.name)
        self.root = self.home / "src"
        self.root.mkdir()
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def write(self, files, root=None):
        for name, body in files.items():
            path = (root or self.root) / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body if isinstance(body, str) else json.dumps(body))

    def index(self, files=(), errors=False):
        self.write(dict(files))
        result = engine.index(self.db, self.root)
        if not errors:
            self.assertEqual(result["errors"], [])
        return result

    def linked(self, start, end):
        return graph.run(self.db, "find_path", node=start, end=end, direction="forward")["path_found"]

    def edges(self, *relations):
        marks = ",".join("?" * len(relations))
        return set(self.db.execute(f"SELECT src,rel,dst FROM edges WHERE rel IN ({marks})", relations))


CALL = "java:cart/" + JAVA + "A.java.A.call"


@unittest.skipUnless(GRAMMARS, "language pack")
class Linking(Workspace):
    def target(self, folder, name="C"):
        return f"java:{folder}/{JAVA}{name}.java.{name}.get"

    def test_hosts_that_must_not_link(self):
        self.write({"orders/" + JAVA + "C.java": controller("/orders")})
        for url in (
            "http://orders.example.com/orders",
            "http://orders.prod/orders",
            "http://my-orders/orders",
            "http://localhost:8080/orders",
            "http://orders/order",
            "http://orders/orders/1",
            "http://orders/orders/",
        ):
            self.index({"cart/" + JAVA + "A.java": client(f'"{url}"')})
            self.assertFalse(self.linked(CALL, self.target("orders")), url)
        self.index({"cart/" + JAVA + "A.java": client('"http://orders.shop.svc.cluster.local/orders"')})
        self.assertTrue(self.linked(CALL, self.target("orders")))

    def test_conflicting_identity_abstains(self):
        name = "spring:\n  application:\n    name: orders\n"
        self.index(
            {
                "one/" + JAVA + "C.java": controller("/orders"),
                "one/src/main/resources/application.yml": name,
                "two/" + JAVA + "C.java": controller("/orders"),
                "two/src/main/resources/application.yml": name,
                "cart/" + JAVA + "A.java": client('"http://orders/orders"'),
            }
        )
        self.assertFalse(self.linked(CALL, self.target("one")))
        self.assertFalse(self.linked(CALL, self.target("two")))
        # An operator can settle the conflict without changing either service.
        registry = {"services": [{"name": "orders", "path": "two"}]}
        self.index({"depvoyage.services.json": registry})
        self.assertFalse(self.linked(CALL, self.target("one")))
        self.assertTrue(self.linked(CALL, self.target("two")))
        (self.root / "depvoyage.services.json").unlink()
        self.index()
        self.assertFalse(self.linked(CALL, self.target("two")))

    def test_monorepo_modules_with_one_name(self):
        self.index(
            {
                "retail/api/pom.xml": "<project/>",
                "retail/api/" + JAVA + "C.java": controller("/orders"),
                "payroll/api/pom.xml": "<project/>",
                "payroll/api/" + JAVA + "C.java": controller("/orders"),
                "cart/" + JAVA + "A.java": client('"http://api/orders"'),
            }
        )
        self.assertFalse(self.linked(CALL, self.target("retail/api")))
        self.assertFalse(self.linked(CALL, self.target("payroll/api")))

    def test_literal_route_wins(self):
        body = """class C {
          @GetMapping("/orders/{id}") String one() { return ""; }
          @GetMapping("/orders/recent") String recent() { return ""; } }"""
        base = "java:orders/" + JAVA + "C.java.C."
        self.index(
            {
                "orders/" + JAVA + "C.java": body,
                "cart/" + JAVA + "A.java": client('"http://orders/orders/recent"'),
            }
        )
        self.assertTrue(self.linked(CALL, base + "recent"))
        self.assertFalse(self.linked(CALL, base + "one"))
        # An unknown segment cannot select the literal route.
        self.index({"cart/" + JAVA + "A.java": client('"http://orders/orders/" + id')})
        self.assertTrue(self.linked(CALL, base + "one"))
        self.assertFalse(self.linked(CALL, base + "recent"))

    def test_unknown_expressions_abstain(self):
        self.write({"orders/" + JAVA + "C.java": controller("/orders")})
        for expression, fields in (
            ('id + "/orders"', ""),
            ('base + "/orders"', "String base;"),
            ('base + "/orders"', 'String base = "http://orders"; void set(String x) { base = x; }'),
            ('base + "/orders"', '@Value("${missing.url}") String base;'),
        ):
            self.index({"cart/" + JAVA + "A.java": client(expression, fields)})
            self.assertFalse(self.linked(CALL, self.target("orders")), (expression, fields))

    def test_configured_base_changes(self):
        settings = "cart/src/main/resources/application.yml"
        self.index(
            {
                "orders/" + JAVA + "C.java": controller("/orders"),
                "legacy/" + JAVA + "C.java": controller("/orders"),
                "cart/" + JAVA + "A.java": client('base + "/orders"', '@Value("${orders.url}") String base;'),
                settings: "orders:\n  url: http://orders\n",
            }
        )
        self.assertTrue(self.linked(CALL, self.target("orders")))
        self.index({settings: "orders:\n  url: http://legacy\n"})
        self.assertFalse(self.linked(CALL, self.target("orders")))
        self.assertTrue(self.linked(CALL, self.target("legacy")))

    def test_deployment_environment(self):
        manifest = """apiVersion: apps/v1
kind: Deployment
metadata: {name: %s}
spec:
  template:
    metadata: {labels: {app: web}}
    spec:
      containers:
      - env:
        - {name: ORDERS_URL, value: "%s"}
        - {name: DB_PASSWORD, value: "hunter2"}
"""
        source = "export function call() { return fetch(process.env.ORDERS_URL + '/orders'); }"
        self.index(
            {
                "orders/" + JAVA + "C.java": controller("/orders"),
                "web/a.ts": source,
                "infra/k8s/web.yaml": manifest % ("web", "http://orders:8080"),
                "infra/k8s/other.yaml": manifest % ("other", "http://elsewhere"),
            }
        )
        self.assertTrue(self.linked("typescript:web/a.ts.call", self.target("orders")))
        self.assertNotIn("hunter2", "\n".join(self.db.iterdump()))

    def test_helm_values_and_secrets(self):
        self.index(
            {
                "orders/" + JAVA + "C.java": controller("/orders"),
                "web/a.ts": "export function call() { return fetch(`${process.env.ORDERS_URL}/orders`); }",
                "web/helm/web/values.yaml": "ORDERS_URL: http://orders.stage.svc\nAPI_KEY: s3cret\n",
                "web/helm/web/values-prod.yaml": "ORDERS_URL: http://orders.prod.svc\n",
            }
        )
        self.assertTrue(self.linked("typescript:web/a.ts.call", self.target("orders")))
        self.assertNotIn("s3cret", "\n".join(self.db.iterdump()))

    def test_gateway_route(self):
        self.index(
            {
                "orders/" + JAVA + "C.java": controller("/v1/{id}"),
                "web/a.ts": "export function call() { return axios.get('https://api.shop.example/orders/v1/7'); }",
                "depvoyage.services.json": {
                    "services": [
                        {
                            "name": "orders",
                            "path": "orders",
                            "gateway": [{"host": "api.shop.example", "prefix": "/orders", "strip": True}],
                        }
                    ]
                },
            }
        )
        self.assertTrue(self.linked("typescript:web/a.ts.call", self.target("orders")))

    def test_node_and_go_routers(self):
        self.index(
            {
                "orders/server.js": "const express = require('express');\nconst app = express();\nconst items = require('./routes/items');\napp.use('/items', items);\n",
                "orders/routes/items.js": "const express = require('express');\nconst router = express.Router();\nfunction read(req, res) {}\nrouter.get('/:id', read);\nmodule.exports = router;\n",
                "stock/main.go": 'package main\nfunc list(c *gin.Context) {}\nfunc main() {\n r := gin.Default()\n v1 := r.Group("/v1")\n v1.GET("/stock/:sku", list)\n cache.GET("/stock/9", list)\n}\n',
                "web/a.ts": "export function one() { return axios.get('http://orders/items/5'); }\nexport function two() { return axios.get('http://stock/v1/stock/9'); }\nexport function three() { return cache.get('/items/5', x); }",
            }
        )
        self.assertTrue(self.linked("typescript:web/a.ts.one", "typescript:orders/routes/items.js.read"))
        self.assertTrue(self.linked("typescript:web/a.ts.two", "go:stock/main.go.list"))
        self.assertEqual(len(self.edges("handles")), 2)

    def test_topics(self):
        producer = 'class P { KafkaTemplate kafkaTemplate; void send() { kafkaTemplate.send(Topics.CREATED, "x"); } }'
        listener = 'class L { @KafkaListener(topics = "%s") void on(String m) {} }'
        send, on = f"java:orders/{JAVA}P.java.P.send", f"java:ship/{JAVA}L.java.L.on"
        self.index(
            {
                "orders/" + JAVA + "P.java": producer,
                "orders/"
                + JAVA
                + "Topics.java": 'class Topics { static final String CREATED = "orders.created"; static final String SECRET = "hunter2"; }',
                "ship/" + JAVA + "L.java": listener % "orders.created",
            }
        )
        self.assertTrue(self.linked(send, on))
        self.index(
            {"orders/" + JAVA + "Topics.java": 'class Topics { static final String CREATED = "orders.v2"; }'}
        )
        self.assertFalse(self.linked(send, on))
        self.index({"ship/" + JAVA + "L.java": listener % "${topic:orders.v2}"})
        self.assertTrue(self.linked(send, on))
        # Separate brokers may reuse a topic name.
        registry = [
            {"name": "orders", "path": "orders", "kafka_cluster": "retail"},
            {"name": "ship", "path": "ship", "kafka_cluster": "logistics"},
        ]
        self.index({"depvoyage.services.json": {"services": registry}})
        self.assertFalse(self.linked(send, on))
        registry[1]["kafka_cluster"] = "retail"
        self.index({"depvoyage.services.json": {"services": registry}})
        self.assertTrue(self.linked(send, on))
        clean = sqlite3.connect(":memory:")
        self.addCleanup(clean.close)
        engine.index(clean, self.root)
        for table in ("edges", "bindings", "words", "concepts"):
            self.assertEqual(
                sorted(self.db.execute(f"SELECT * FROM {table}"), key=repr),
                sorted(clean.execute(f"SELECT * FROM {table}"), key=repr),
                table,
            )

    def test_constant_secrets_are_not_retained(self):
        self.index(
            {
                "a/"
                + JAVA
                + "K.java": 'class K { static final String TOKEN = "abc123"; static final String HOST_URL = "http://u:pw@h/x"; }'
            }
        )
        self.assertEqual(
            self.db.execute("SELECT count(*) FROM bindings WHERE role='svc_const'").fetchone(), (0,)
        )

    def test_registry_validation(self):
        for entry in (
            {"name": "a"},
            {"name": "a", "path": "../b"},
            {"name": "a", "path": "b", "owner": "someone"},
            {"name": "a", "path": "b", "extra": 1},
            {"name": "a", "path": "b", "hosts": ["Bad Host"]},
        ):
            with self.assertRaises(ValueError, msg=entry):
                services.declarations("depvoyage.services.json", json.dumps({"services": [entry]}), [])


@unittest.skipUnless(installed("yaml", "tree_sitter", "tree_sitter_typescript"), "YAML and TypeScript")
class Schemas(Workspace):
    def test_graphql(self):
        schema = '"""type Query { no: Int }"""\ntype Query {\n  order(id: ID! = 1): Order! @auth(role: "x")\n  carts: [Cart!]!\n}\ntype Order { id: ID }\nextend type Mutation { pay(id: ID): Order }\n'
        self.assertEqual(
            [(e[2], e[3]) for e in extract("s/schema.graphqls", schema)],
            [("graphql:Query.order", 3), ("graphql:Query.carts", 4), ("graphql:Mutation.pay", 7)],
        )
        operation = "query Page($id: ID!) { latest: order(id: $id) { id carts } ...Rest }\nfragment Rest on Query { carts { id } }\n"
        self.assertEqual([e[2] for e in extract("w/page.graphql", operation)], ["graphql:Query.order"])
        self.index({"s/schema.graphqls": schema, "w/a.ts": "const Q = gql`\n query { order { id } }\n`;"})
        result = graph.run(self.db, "impact_summary", path="s/schema.graphqls")
        self.assertEqual([g["service"] for g in result["groups"]], ["w"])

    def test_asyncapi(self):
        two = "asyncapi: 2.6.0\nchannels:\n  orders.created:\n    subscribe: {}\n  orders.pay:\n    publish: {}\n"
        self.assertEqual(
            [(e[1], e[2]) for e in extract("a/asyncapi.yaml", two)],
            [("publishes", "topic:orders.created"), ("consumes", "topic:orders.pay")],
        )
        three = "asyncapi: 3.0.0\nchannels:\n  made: {address: orders.created}\noperations:\n  send: {action: send, channel: {$ref: '#/channels/made'}}\n"
        self.assertEqual(
            [(e[1], e[2]) for e in extract("a/specs/x.yaml", three)], [("publishes", "topic:orders.created")]
        )
        self.assertEqual(extract("a/specs/x.yaml", "title: unrelated"), [])

    def test_sql(self):
        source = """-- from comments
CREATE TABLE IF NOT EXISTS shop."Orders" (id int REFERENCES carts(id));
WITH recent AS (SELECT * FROM orders) SELECT 'from secrets' FROM recent JOIN items ON true;
INSERT INTO audit SELECT * FROM generate_series(1, 2);
"""
        self.assertEqual(
            {(e[1], e[2]) for e in extract("a/x.sql", source)},
            {
                ("defines_table", "table:shop.orders"),
                ("writes_table", "table:audit"),
                ("reads_table", "table:carts"),
                ("reads_table", "table:orders"),
                ("reads_table", "table:items"),
            },
        )
        self.index({"a/x.sql": "CREATE TABLE users (id int);", "b/y.sql": "SELECT * FROM users;"})
        self.assertEqual(graph.run(self.db, "impact_summary", path="a/x.sql")["totals"]["services"], 0)
        registry = [{"name": n, "path": n, "database": "core"} for n in "ab"]
        self.index({"depvoyage.services.json": {"services": registry}})
        self.assertEqual(graph.run(self.db, "impact_summary", path="a/x.sql")["totals"]["services"], 1)

    def test_shared_database_separates_schemas(self):
        self.index(
            {
                "depvoyage.services.json": {
                    "services": [{"name": n, "path": n, "database": "db"} for n in "ab"]
                },
                "a/write.sql": "INSERT INTO finance.orders VALUES (1)",
                "b/read.sql": "SELECT * FROM sales.orders",
            }
        )
        self.assertEqual(graph.run(self.db, "impact_summary", path="a/write.sql")["totals"]["services"], 0)
        self.index({"b/read.sql": "SELECT * FROM finance.orders"})
        self.assertEqual(graph.run(self.db, "impact_summary", path="a/write.sql")["totals"]["services"], 1)

    def test_package_versions(self):
        self.index(
            {
                "sdk/package.json": {"name": "@shop/sdk", "version": "3.0.0"},
                "web/package.json": {"dependencies": {"@shop/sdk": "^2.1.0"}},
                "app/package.json": {"dependencies": {"@shop/sdk": "3.0.0"}},
                "pay/package.json": {"dependencies": {"@shop/sdk": "git+ssh://x"}},
                "job/requirements.txt": "shop-sdk==2.0\nother>=1\n",
                "go/go.mod": "module x\nrequire example.com/sdk v1.2.3\n",
            }
        )
        inventory = dashboard_views.inventory(self.db, "npm")
        self.assertEqual(inventory["packages"], ["npm:@shop/sdk"])
        self.assertEqual(inventory["versions"], {"npm:@shop/sdk": ["3.0.0", "^2.1.0", None]})
        self.assertEqual(dashboard_views.inventory(self.db, offset=50)["versions"], {})
        versions = dashboard_views.inventory(self.db)["versions"]
        result = graph.run(self.db, "package_usage", package="npm:@shop/sdk")
        self.assertEqual(result["services_by_version"], {"(unspecified)": 1, "3.0.0": 1, "^2.1.0": 1})
        self.assertEqual(result["provided_by"], ["sdk/package.json"])
        for package, version in (("pypi:shop-sdk", "==2.0"), ("gomod:example.com/sdk", "v1.2.3")):
            self.assertEqual(versions[package], [version])
            self.assertEqual(
                graph.run(self.db, "package_usage", package=package)["services_by_version"], {version: 1}
            )
        with self.assertRaises(ValueError):
            graph.run(self.db, "package_usage", package="npm:x y")
        self.assertEqual(
            graph.run(self.db, "impact_summary", path="sdk/package.json")["totals"]["services"], 3
        )


class Impact(Workspace):
    def test_scoped_file_list_and_changed_paths(self):
        self.index({
            "cart/api.py": "def f(): pass",
            "cart/src/broken.py": "def invalid(",
            "cart/CODEOWNERS": "* @shop/cart\n",
            "cart2/api.py": "def hidden(): pass",
        }, errors=True)
        self.db.execute("INSERT INTO edges VALUES('cart/api.py','f','calls','unresolved:target',1)")
        self.db.commit()
        graph.restrict(self.db, ["cart"])
        page = graph.run(self.db, "list_files", folder="cart", query=".PY", limit=1)
        self.assertEqual((page["total"], page["next_offset"]), (2, 1))
        self.assertFalse(page["files"][0]["source_available"])
        self.assertEqual(page["files"][0]["owners"], ["team:shop/cart"])
        self.assertEqual(graph.run(self.db, "list_files", status="unresolved")["total"], 1)
        self.assertEqual(graph.run(self.db, "list_files", status="errors")["total"], 1)
        self.assertEqual(graph.run(self.db, "list_files", folder="cart2")["total"], 0)
        result = graph.run(self.db, "impact_summary", paths=["cart/api.py", "cart2/api.py"])
        self.assertEqual(result["changed_owners"], ["team:shop/cart"])
        self.assertEqual(result["unknown_paths"], ["cart2/api.py"])
        self.assertFalse(result["complete"])
        for args in ({"paths": []}, {"paths": ["x"] * 101}, {"paths": ["x"], "path": "y"}):
            with self.assertRaises(ValueError):
                graph.run(self.db, "impact_summary", **args)

    def fixture(self, count=230):
        files = {"orders/api.py": 'def publish():\n    broker.publish("order.events", 1)\n'}
        for i in range(count):
            files[f"svc{i:03}/run.py"] = '@broker.subscriber("order.events")\ndef on(event): pass\n'
            files[f"svc{i:03}/CODEOWNERS"] = f"* @shop/team{i % 7}\n"
        self.index(files)

    def test_coverage_limits_and_map(self):
        self.fixture(3)
        self.db.execute("INSERT INTO edges VALUES('orders/api.py','x','calls','unresolved:x',1)")
        result = graph.run(self.db, "impact_summary", path="orders/api.py", limit=1)
        self.assertEqual(result["next_offset"], 1)
        mixed = graph.run(self.db, "impact_summary", nodes=["topic:order.events", "topic:unknown"])
        self.assertFalse(mixed["complete"])
        self.assertEqual(mixed["unknown_nodes"], ["topic:unknown"])
        self.assertEqual(len(dashboard_views.service_map(self.db, "orders/")["dependents"]), 3)
        self.assertEqual(len(dashboard_views.service_map(self.db, "svc000/")["dependencies"]), 1)
        with patch("depvoyage.impact.SEEDS", 0):
            result = graph.run(self.db, "impact_summary", path="orders/api.py")
            self.assertFalse(result["complete"])
            self.assertIn("seed_limit", result["search_incomplete"])
            self.assertGreater(result["omitted_seeds"], 0)

    def test_complete_totals_and_pages(self):
        self.fixture()
        start = {"node": "python:orders/api.py.publish"}
        first = graph.run(self.db, "impact_summary", **start, limit=200)
        self.assertEqual(
            first["totals"],
            {"services": 230, "teams": 7, "files": 230, "unowned_services": 0, "own_service_files": 0},
        )
        self.assertTrue(first["complete"])
        second = graph.run(self.db, "impact_summary", **start, limit=200, offset=first["next_offset"])
        self.assertIsNone(second["next_offset"])
        self.assertEqual(len({g["service"] for g in first["groups"] + second["groups"]}), 230)
        cited = first["groups"][0]["evidence"][0]
        self.assertIn(
            "subscriber",
            graph.get_evidence(self.db, cited["path"], cited["line"], cited["digest"])["untrusted_excerpt"],
        )
        teams = graph.run(self.db, "impact_summary", path="orders/api.py", group_by="team")
        self.assertEqual(sum(g["service_count"] for g in teams["groups"]), 230)
        shallow = graph.run(self.db, "impact_summary", **start, depth=1)
        self.assertFalse(shallow["complete"])
        self.assertEqual(graph.run(self.db, "impact_summary", node="topic:none")["status"], "unknown_start")
        for bad in ({}, {"node": "a", "path": "b"}):
            with self.assertRaises(ValueError):
                graph.run(self.db, "impact_summary", **bad)

    def test_direction_and_scope(self):
        self.index(
            {
                "orders/api.py": 'app = FastAPI()\n@app.get("/orders")\ndef read(): pass\n',
                "cart/run.py": 'import requests\ndef load(): return requests.get("http://orders/orders")\n',
                "web/run.py": 'import requests\ndef page(): return requests.get("http://cart/none")\n',
            }
        )
        names = [g["service"] for g in graph.run(self.db, "impact_summary", service="orders")["groups"]]
        self.assertEqual(names, ["cart"])
        # Changing a caller does not affect the service it calls.
        self.assertEqual(graph.run(self.db, "impact_summary", service="cart")["totals"]["services"], 0)
        graph.restrict(self.db, ["orders"])
        self.assertEqual(graph.run(self.db, "impact_summary", service="orders")["totals"]["services"], 0)

    def test_owners(self):
        self.index(
            {
                "mono/.github/CODEOWNERS": "* @shop/platform\n/services/cart/ @shop/cart @ada\n*.md docs@shop.example\n/services/open/\n",
                "mono/services/cart/run.py": "x = 1",
                "mono/services/open/run.py": "x = 1",
                "mono/tool.py": "x = 1",
                "pay/run.py": "x = 1",
                "depvoyage.services.json": {
                    "services": [{"name": "pay", "path": "pay", "owner": "team:money"}]
                },
            }
        )
        catalog = services.Catalog(self.db)
        self.assertEqual(
            catalog.owners("mono/services/cart/run.py"), (["team:shop/cart", "team:ada"], "codeowners")
        )
        self.assertEqual(catalog.owners("mono/services/open/run.py"), ([], None))
        self.assertEqual(catalog.owners("mono/tool.py")[0], ["team:shop/platform"])
        self.assertEqual(catalog.owners("mono/a/b.md")[0], ["team:docs@shop.example"])
        self.assertEqual(catalog.owners("pay/run.py"), (["team:money"], "registry"))
        for rule, path, expected in (
            ("docs/*", "docs/a.md", True),
            ("docs/*", "docs/x/a.md", False),
            ("apps/", "x/apps/a", True),
            ("/apps", "x/apps/a", False),
            ("**/logs", "a/b/logs/c", True),
            ("*.js", "a/b.jsx", False),
        ):
            self.assertEqual(bool(services.pattern(rule).fullmatch(path)), expected, (rule, path))

    @unittest.skipUnless(installed("yaml"), "YAML")
    def test_backstage_owner(self):
        self.index(
            {
                "a/catalog-info.yaml": "kind: Component\nmetadata: {name: billing}\nspec: {owner: 'group:default/money'}\n",
                "a/run.py": "x = 1",
            }
        )
        self.assertEqual(services.Catalog(self.db).owners("a/run.py"), (["team:money"], "backstage"))
        self.assertEqual(graph.run(self.db, "list_services")["services"][0]["service"], "billing")

    def test_gate_scope(self):
        benchmark_agent.fixture(self.root, ("supports",), 0)
        self.index()
        before = impact_gate.evaluate(self.db, benchmark_agent.QUESTION, ["paid"])
        self.assertEqual(before[0], 0)
        self.index({"legacy/old.py": "print 'x'"}, errors=True)
        after = impact_gate.evaluate(self.db, benchmark_agent.QUESTION, ["paid"])
        self.assertEqual(after[0], before[0])
        self.assertEqual(after[1]["parse_errors"], {"in_scope": 0, "elsewhere": 1})
        self.assertEqual(after[1]["actions"], before[1]["actions"])
        touched = impact_gate.evaluate(self.db, benchmark_agent.QUESTION, ["paid"], paths=["legacy/old.py"])
        self.assertEqual(touched[0], 2)
        self.assertEqual(impact_gate.evaluate(self.db, benchmark_agent.QUESTION, ["paid"], strict=True)[0], 2)
        self.assertEqual(touched[1]["parse_errors"]["in_scope"], 1)


class Publication(Workspace):
    def shard(self, name, files, **options):
        root = self.home / ("part-" + name)
        self.write(files, root)
        for repo in {p.partition("/")[0] for p in files}:
            for args in (("init", "-q"), ("add", "-A"), ("commit", "-qm", "x")):
                subprocess.run(
                    ["git", "-C", str(root / repo), "-c", "user.name=T", "-c", "user.email=t@example.org"]
                    + ["-c", "commit.gpgsign=false", *args],
                    check=True,
                )
        path = self.home / (name + ".sqlite")
        with closing(sqlite3.connect(path)) as db:
            engine.index(db, root, True, **options)
        return path

    def test_partial_failure(self):
        a = self.shard(
            "a",
            {"cart/a.py": 'import requests\ndef call(): return requests.get("http://orders/orders")\n'},
            code=True,
        )
        b = self.shard(
            "b",
            {
                "orders/api.py": 'app=FastAPI()\n@app.get("/orders")\ndef get(): pass\n',
                "orders/old.py": "print 'x'\n",
            },
            code=True,
        )
        output = self.home / "replica"
        report = {}
        self.assertEqual(publish_index.publish(output, [a, b], report=report), 2)
        self.assertEqual(report["parse_errors"], {"orders/": 1})
        with closing(publish_index.reader(output)) as db:
            self.assertTrue(
                graph.run(db, "find_path", node="python:cart/a.py.call", end="python:orders/api.py.get")[
                    "path_found"
                ]
            )
            self.assertEqual(
                graph.run(db, "search_code", query="FastAPI")["matches"][0]["path"], "orders/api.py"
            )
        # A damaged shard keeps its last good facts and is reported.
        b.write_bytes(b"not a database")
        self.assertEqual(publish_index.publish(output, [a, b], report=report), 2)
        self.assertEqual([r["shard"] for r in report["quarantined"]], ["b.sqlite"])
        self.assertEqual(report["carried_forward"][0]["checkouts"], ["orders/"])
        with closing(publish_index.reader(output)) as db:
            self.assertTrue(
                graph.run(db, "find_path", node="python:cart/a.py.call", end="python:orders/api.py.get")[
                    "path_found"
                ]
            )
        with closing(publish_index.reader(output)) as db:
            self.assertEqual(graph.index_status(db)["stale_repositories"], ["orders"])
            graph.restrict(db, ["cart"])
            self.assertEqual(graph.index_status(db)["stale_repositories"], [])
        with self.assertRaises(ValueError):
            publish_index.publish(output, [a, b], strict=True)
        with self.assertRaises(ValueError):
            publish_index.publish(self.home / "none", [b])

    def test_mixed_source_search(self):
        a = self.shard("a", {"cart/a.py": "def f(): pass\n"}, code=True)
        b = self.shard("b", {"orders/a.py": "def f(): pass\n"})
        report = {}
        publish_index.publish(self.home / "replica", [a, b], report=report)
        self.assertFalse(report["source_search"])
        with closing(publish_index.reader(self.home / "replica")) as db:
            self.assertFalse(graph.index_status(db)["source_search"])


if __name__ == "__main__":
    unittest.main()
