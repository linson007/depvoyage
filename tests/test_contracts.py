import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine, graph
from depvoyage.extractors import extract
from tests.support import INSTALLED

SPEC = """openapi: 3.0.3
servers:
  - url: https://warehouse.example/api/
paths:
  /items/{id}:
    get:
      operationId: getItem
    delete:
      operationId: deleteItem
"""


@unittest.skipUnless(importlib.util.find_spec("yaml"), "Install PyYAML")
class Contracts(unittest.TestCase):
    def test_methods_and_source_locations(self):
        edges = extract("server/openapi.yml", SPEC)
        self.assertEqual(
            edges,
            [
                (
                    "http:GET https://warehouse.example/api/items/{}",
                    "defines_operation",
                    "operation:server/getItem",
                    7,
                ),
                (
                    "http:DELETE https://warehouse.example/api/items/{}",
                    "defines_operation",
                    "operation:server/deleteItem",
                    9,
                ),
            ],
        )
        self.assertEqual(
            extract("server/openapi.yml", SPEC.replace("warehouse.example", "user@warehouse.example")), []
        )
        with self.assertRaises(ValueError):
            extract("server/openapi.yml", "openapi: [")

    @unittest.skipUnless(
        INSTALLED and importlib.util.find_spec("tree_sitter_java"), "Install language pack and compiler"
    )
    def test_contract_change_and_visibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for folder in ("web", "server", "different"):
                (root / folder).mkdir()
            spec = root / "server/openapi.yml"
            spec.write_text(SPEC)
            (root / "web/items.ts").write_text("""
class Inventory {
  base = 'https://warehouse.example/api/items/';
  read(id: number) { return this.http.get(this.base + id); }
  change(id: number) { return this.http.put(this.base + id); }
}
""")
            for folder in ("server", "different"):
                (root / folder / "Handler.java").write_text("""
class Handler implements InventoryApi {
    @Override public Item getItem() { return null; }
    @Override public void deleteItem() {}
}
""")
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)

            def lookup(method="read"):
                result = graph.run(
                    db,
                    "expand_node",
                    node="typescript:web/items.ts.Inventory." + method,
                    direction="forward",
                    depth=3,
                )
                return [f["target"] for f in result["evidence"] if f["relation"] == "implemented_by"]

            self.assertFalse(engine.index(db, root, typescript=True)["errors"])
            self.assertEqual(lookup(), ["java:server/Handler.java.Handler.getItem"])
            self.assertEqual(lookup("change"), [])
            spec.write_text(SPEC.replace("warehouse.example", "inventory.example"))
            self.assertEqual(engine.index(db, root, typescript=True)["reindexed"], 1)
            self.assertEqual(lookup(), [])
            spec.write_text(SPEC)
            engine.index(db, root, typescript=True)
            graph.restrict(db, ["web"])
            self.assertEqual(lookup(), [])

    def test_impact_uses_request_bodies_only(self):
        source = """openapi: 3.0.1
paths:
  /items:
    post:
      operationId: createItem
      requestBody:
        content:
          application/json:
            schema: {$ref: '#/components/schemas/Item'}
    get:
      operationId: readItems
      responses:
        '200':
          content:
            application/json:
              schema: {$ref: '#/components/schemas/Item'}
components:
  schemas:
    Item:
      allOf:
        - $ref: '#/components/schemas/Base'
    Base:
      properties:
        count: {type: integer}
      required: [count]
"""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "server").mkdir()
            contract = root / "server/openapi.yaml"
            contract.write_text(source)
            db = sqlite3.connect(":memory:")
            self.addCleanup(db.close)
            engine.index(db, root)
            field = "field:server/openapi.yaml#Base.count"
            result = graph.run(db, "field_impact", node=field)
            self.assertEqual(result["operations"], ["operation:server/createItem"])
            self.assertTrue(result["listed_required"])
            self.assertTrue(
                graph.run(db, "simulate_change", node=field, new_type="string")["potential_conflicts"]
            )
            contract.write_text(source.replace("required: [count]", "required: []"))
            engine.index(db, root)
            self.assertFalse(graph.run(db, "field_impact", node=field)["listed_required"])
            graph.restrict(db, ["clients"])
            self.assertFalse(graph.run(db, "field_impact", node=field)["operations"])
