"""Cross-interface acceptance cases for evidence, scope, moves and pagination."""

import json
import sqlite3
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from depvoyage import (
    change_report,
    dashboard_browse,
    engine,
    graph,
    onboarding,
    pr_report,
    relations,
    review,
    test_selection,
    web,
)

PUBLISH = 'def send():\n    broker.publish("order.events", 1)\n'
SUBSCRIBE = '@broker.subscriber("order.events")\ndef receive(event): pass\n'
ROUTE = '@app.get("/health")\ndef ready(): pass\n'


class Reliability(unittest.TestCase):
    def build(self, files):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        root = Path(folder.name).resolve()
        for path, body in files.items():
            (root / path).parent.mkdir(exist_ok=True, parents=True)
            (root / path).write_text(body)
        db = sqlite3.connect(":memory:")
        self.addCleanup(db.close)
        engine.index(db, root)
        return db, root

    def test_draft_choices_only_select_current_citations_and_tests(self):
        db, _ = self.build({"orders/pub.py": PUBLISH, "cart/sub.py": SUBSCRIBE})
        report = change_report.build(db, ["orders/pub.py", "missing.py"])
        report["removed_contracts"] = [
            dict(target="topic:old", path="orders/pub.py", line=1, indexed_at="old", callers=[])
        ]
        report["impact"]["tests"]["candidates"] = [dict(path="orders/test.py", reason="Example")]
        entries = []
        draft = change_report.markdown(report, choices=entries)
        self.assertEqual(draft, change_report.markdown(report))
        self.assertEqual({e["kind"] for e in entries}, {"test", "citation"})
        excluded = {e["line"] for e in entries}
        kept = "\n".join(text for i, text in enumerate(draft.split("\n")) if i not in excluded)
        self.assertIn("topic:old", kept)
        self.assertIn("missing.py", kept)
        self.assertIn("unknown_start", kept)
        self.assertNotIn("cart/sub.py", kept)
        self.assertNotIn("orders/test.py", kept)

    def test_draft_pins_impact_continuation_or_requests_refresh(self):
        db, _ = self.build({"orders/pub.py": PUBLISH, "cart/sub.py": SUBSCRIBE})
        report = change_report.build(db, ["orders/pub.py"])
        report["impact"]["next_offset"] = 200
        token = report["impact"]["analysis"]["generation"]
        self.assertIn(f"offset 200 using `expected_generation` `{token}`", change_report.markdown(report))
        report["impact"]["analysis"]["generation"] = None
        draft = change_report.markdown(report)
        self.assertIn("Refresh and restart", draft)
        self.assertNotIn("offset 200", draft)

    def test_invisible_and_unparsed_subscribers(self):
        db, root = self.build({"orders/pub.py": PUBLISH, "cart/sub.py": SUBSCRIBE})
        paths = ["orders/pub.py"]
        self.assertEqual(change_report.build(db, paths)["impact"]["totals"]["services"], 1)
        (root / "cart/sub.py").write_text(SUBSCRIBE + "def broken(")
        engine.index(db, root)
        report = change_report.build(db, paths)
        impact = report["impact"]
        self.assertTrue(impact["complete"])
        self.assertEqual(impact["totals"]["services"], 0)
        self.assertIn("other_parse_errors", report["gaps"])
        self.assertEqual(impact["analysis"]["evidence"], "limited")
        self.assertIn("1 visible file could not be parsed", change_report.markdown(report))
        self.assertIn("working tree unchecked", change_report.markdown(report))
        call = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "impact_summary", "arguments": {"paths": paths}},
        }
        response = engine.dispatch(db, call, compact=True)["result"]["content"][0]
        self.assertEqual(json.loads(response["text"])["analysis"], impact["analysis"])
        graph.restrict(db, ["orders"])
        restricted = change_report.build(db, paths)
        self.assertNotIn("other_parse_errors", restricted["gaps"])
        self.assertEqual(restricted["impact"]["analysis"]["evidence"], "visible_index_only")
        with self.assertRaises(ValueError):
            change_report.build(db, paths, root=root)

    def test_unavailable_and_unknown(self):
        db, root = self.build({"orders/pub.py": PUBLISH})
        with patch("depvoyage.dashboard_views.os.open", side_effect=PermissionError):
            report = change_report.build(db, ["orders/pub.py"], root=root)
        self.assertEqual(report["snapshot"]["files"][0]["state"], "unavailable")
        self.assertIn("working_tree_changed", report["gaps"])
        report = change_report.build(db, ["orders/missing.py"], root=root)
        self.assertEqual(report["impact"]["analysis"]["working_tree"], "unchecked")
        self.assertIn("unknown_start", report["gaps"])

    def test_unique_moves_and_removals(self):
        for files, moved in [
            ({"orders/new.py": ROUTE}, True),
            ({"cart/new.py": ROUTE}, False),
            ({"orders/new.py": ROUTE.replace("get", "post")}, False),
            ({"orders/new.py": ROUTE, "orders/two.py": ROUTE}, False),
            ({"orders/new.py": "pass"}, False),
        ]:
            with self.subTest(files=files):
                db, root = self.build({"orders/api.py": ROUTE})
                head, _ = self.build(files)
                result = review.compare(db, head)
                self.assertEqual(bool(result["route_moves"]), moved)
                self.assertEqual(
                    any(r["category"] == "removed_route" for r in result["candidates"]), not moved
                )
                db.rollback()
                (root / "orders/api.py").unlink()
                for path, body in files.items():
                    (root / path).parent.mkdir(exist_ok=True)
                    (root / path).write_text(body)
                engine.index(db, root)
                for table in ("edges", "bindings"):
                    sql = f"SELECT * FROM {table}"
                    self.assertEqual(set(db.execute(sql)), set(head.execute(sql)))

    def test_route_parameters_preserve_literal_constraints(self):
        for before, after, moved in [
            ("/orders/{id}", "/orders/{order}", True),
            ("/orders/{id}.json", "/orders/{id}.xml", False),
            ("/orders/{id:int}", "/orders/{id:str}", False),
        ]:
            with self.subTest(before=before, after=after):
                base, _ = self.build({"orders/before.py": ROUTE.replace("/health", before)})
                head, _ = self.build({"orders/after.py": ROUTE.replace("/health", after)})
                self.assertEqual(bool(review.compare(base, head)["route_moves"]), moved)

    def test_real_multi_batch(self):
        orders = {f"orders/p{i}.py": PUBLISH.replace("order.events", f"topic.{i}") for i in range(101)}
        cart = {f"cart/c{i}.py": SUBSCRIBE.replace("order.events", f"topic.{i}") for i in range(101)}
        base, _ = self.build(orders)
        head, _ = self.build({p: body + "    pass\n" for p, body in orders.items()})
        shared, _ = self.build({**orders, **cart})
        report = pr_report.build(base, head, lambda **kw: graph.run(shared, "impact_summary", **kw))
        self.assertFalse(report["incomplete"])
        self.assertEqual(report["services"][0]["files"], 101)
        self.assertNotIn("files_lower_bound", report["services"][0])

    def test_overlap_distance_and_aggregate_only(self):
        def run(nodes, **kw):
            hops, paths = (3, ["a", "b"]) if "x" in nodes else (1, ["b", "c"])
            group = {
                "root": "cart",
                "service": "cart",
                "files": 2,
                "hops": hops,
                "evidence": [hops],
                "owners": [],
                "relations": [],
            }
            if kw.get("detail"):
                group["member_paths"] = paths
            return {
                "groups": [group],
                "parse_errors": {},
                "unresolved_calls": {"total": 0},
                "search_incomplete": [],
                "next_offset": None,
            }

        with patch.object(pr_report, "BATCH", 1):
            for nodes in (["x", "y"], ["y", "x"]):
                service = pr_report.dependents(run, nodes, set())[0][0]
                self.assertEqual((service["files"], service["hops"], service["evidence"]), (3, 1, [1]))
            run.remote = True
            aggregate = pr_report.dependents(run, ["x", "y"], set())[0][0]
            self.assertEqual(aggregate["files"], 2)
            self.assertTrue(aggregate["files_lower_bound"])

    def test_inventory_cache_refresh_and_scope(self):
        db, root = self.build(
            {"orders/pub.py": PUBLISH, "orders/CODEOWNERS": "* @first\n", "cart/sub.py": SUBSCRIBE}
        )

        def page(**filters):
            return dashboard_browse.browse(db, web.LINKS, "files", filters=filters)

        initial = page(query="pub.py")
        self.assertIn("team:first", initial["items"][0]["owners"])
        initial["items"][0]["owners"].clear()
        self.assertTrue(page(query="pub.py")["items"][0]["owners"])
        (root / "orders/CODEOWNERS").write_text("* @second\n")
        engine.index(db, root)
        self.assertIn("team:second", page(query="pub.py")["items"][0]["owners"])
        graph.restrict(db, ["orders"])
        self.assertNotIn("cart", json.dumps(page()))
        self.assertEqual(page(query="sub.py")["total"], 0)

    def test_filters_reuse_only_a_matching_snapshot(self):
        db, _ = self.build({f"svc/file{i:03}.py": "pass" for i in range(60)})
        cache = {}

        def page(filters, offset=0, changed=()):
            return dashboard_browse.browse(
                db, web.LINKS, "files", filters=filters, offset=offset, cache=cache, changed=changed
            )

        with patch.object(dashboard_browse, "filter_rows", wraps=dashboard_browse.filter_rows) as select:
            query = {"query": "file", "sort": "service"}
            first = page(query)
            first["items"][0]["path"] = "changed"
            self.assertEqual(
                page(dict(reversed(list(query.items()))), 25)["items"][0]["path"], "svc/file025.py"
            )
            self.assertEqual(page(query)["items"][0]["path"], "svc/file000.py")
            self.assertEqual(select.call_count, 1)
            query["query"] = "file030"
            self.assertEqual(page(query)["total"], 1)
            self.assertEqual(select.call_count, 2)
            query["status"] = "changed"
            self.assertEqual(page(query)["total"], 0)
            self.assertEqual(page(query, changed={"svc/file030.py"})["total"], 1)
            self.assertEqual(page(query)["total"], 0)
            self.assertEqual(select.call_count, 4)

    def test_dashboard_reader_observes_commits_and_replacements(self):
        _, root = self.build({"orders/pub.py": PUBLISH})
        path = root.parent / (root.name + ".sqlite")
        self.addCleanup(path.unlink, missing_ok=True)
        reader = dashboard_browse.Reader()
        self.addCleanup(reader.close)
        writer = sqlite3.connect(path)
        self.addCleanup(writer.close)
        writer.execute("PRAGMA journal_mode=WAL")
        engine.index(writer, root)

        def page():
            with reader.snapshot(path) as (db, cache):
                return dashboard_browse.browse(db, web.LINKS, "files", filters={"query": "pub"}, cache=cache)

        self.assertEqual(page()["total"], 1)
        with writer:
            writer.execute("UPDATE files SET error='bad'")
        self.assertEqual(page()["items"][0]["error"], "bad")
        # A file replacement requires a checkpointed database with no live WAL.
        reader.close()
        writer.execute("PRAGMA journal_mode=DELETE")
        writer.close()
        other = root / "new.sqlite"
        replacement = sqlite3.connect(other)
        try:
            engine.index(replacement, root)
        finally:
            replacement.close()
        page()
        other.replace(path)
        self.assertFalse(page()["items"][0]["error"])

    def test_test_index_covers_conventions(self):
        db, _ = self.build({"orders/pub.py": PUBLISH})
        examples = [
            "src/ShopIT.java",
            "ITShop.java",
            "spec/login.ts",
            "tests/login.py",
            "shop_test.go",
            "ShopSpec.kt",
            "a.test.js",
        ]
        self.assertTrue(all(map(test_selection.is_test, examples)))
        db.executemany("INSERT INTO files VALUES (?,'',NULL)", [(path,) for path in examples])
        query = "SELECT path FROM files WHERE " + test_selection.CANDIDATE_SQL
        self.assertEqual({p for (p,) in db.execute(query)}, set(examples))
        self.assertIn("test_candidates", str(list(db.execute("EXPLAIN QUERY PLAN " + query))))

    def test_naming_prefilter_keeps_unicode_history_and_annotations(self):
        db, _ = self.build({"shop/strasse.py": "pass"})
        extras = ["shop/test_Straße.py", "shop/Strasse.java", "other/test_strasse.py", "shop/test_peer.py"]
        extras += [f"shop/test_unused_{i}.py" for i in range(500)]
        db.executemany("INSERT INTO files VALUES (?,'',NULL)", [(p,) for p in extras])
        db.execute("INSERT INTO bindings VALUES ('shop/Strasse.java','Test','java_test','works',5)")
        for path in ("shop/strasse.py", "shop/test_peer.py"):
            db.executemany("INSERT INTO history VALUES (?,?,1,NULL)", [(path, c) for c in ("a", "b")])
        with patch.object(test_selection, "stem", wraps=test_selection.stem) as normalize:
            result = graph.run(db, "impact_summary", paths=["shop/strasse.py"])
        self.assertEqual(
            {r["path"] for r in result["tests"]["candidates"]},
            {"shop/test_Straße.py", "shop/test_peer.py", "shop/Strasse.java"},
        )
        self.assertLess(normalize.call_count, 10)

    def test_discovery_is_only_a_draft(self):
        db, _ = self.build({"orders/api.py": ROUTE})
        result = graph.run(db, "plan_business_change", requirement="GET /health")
        self.assertEqual(result["matches"], [])
        draft = result["discovery"][0]["mapping_draft"]
        self.assertEqual(draft["target"], "route:GET /health")
        self.assertFalse(db.execute("SELECT * FROM edges WHERE rel='implements'").fetchone())

    def test_profiles_preserved(self):
        _, root = self.build({})
        path = root / "index.sqlite"
        compact = onboarding.server(path, compact=True)
        for client in ("claude", "codex", "cursor"):
            written = onboarding.configure(root, client, compact)
            self.assertEqual(
                onboarding.configure(root, client, onboarding.server(path), check_only=True), written
            )
            self.assertIn("--compact", written.read_text())
            with self.assertRaises(ValueError):
                onboarding.configure(
                    root, client, onboarding.server(path.with_suffix(".other")), check_only=True
                )

    def test_relation_policy(self):
        for relation, side, provenance, families, removal in [
            ("handles", "target", "static", {"http", "spring"}, "removed_route"),
            ("publishes", "target", "static", {"topics"}, "removed_publisher"),
            ("consumes", "source", "static", {"topics"}, "removed_subscription"),
            ("feign_calls", "source", "inferred", {"http"}, "removed_feign_target"),
            ("resolves_to", "both", "configuration", {"topics", "http"}, None),
            ("java_calls", "source", "compiler", set(), None),
            ("observed_call", "source", "observed", set(), None),
            ("mentions", "neither", "documented", set(), None),
        ]:
            with self.subTest(relation=relation):
                self.assertEqual(relation in relations.SOURCE_DEPENDS, side in ("source", "both"))
                self.assertEqual(relation in relations.TARGET_DEPENDS, side in ("target", "both"))
                self.assertEqual(relations.PROVENANCE.get(relation, "static"), provenance)
                self.assertEqual(relations.families([], [relation]), families)
                self.assertEqual(relations.REMOVED.get(relation), removal)
