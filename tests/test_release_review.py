"""Version 1.1 cross-interface review, privacy, performance and study regressions."""

import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import Mock

from benchmarks import benchmark_study
from depvoyage import ci_publish, dashboard_browse, engine, evidence, graph, web
from tests.test_hub import commit
from tests.test_team_workflow import request


class ReleaseReview(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        self.root = self.home / "commerce"
        self.root.mkdir()
        web.sample(self.root)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)

    def test_every_paged_tool_rejects_a_generation_from_another_scope(self):
        engine.index(self.db, self.root)
        token = evidence.token(self.db)
        graph.restrict(self.db, ["orders"])
        cases = {
            "workspace_report": {},
            "list_symbols": {},
            "impact_summary": {"paths": ["orders/api.py"]},
            "package_usage": {"package": "npm:shop"},
            "list_files": {},
            "list_services": {},
            "next_investigation_step": {"trace": "a" * 32, "environment": "prod", "after": "b" * 16},
        }
        paged = {
            t["name"] for t in graph.TOOLS if {"offset", "after"} & t["inputSchema"]["properties"].keys()
        }
        self.assertEqual(paged, cases.keys())
        for name, args in cases.items():
            if "after" not in args:
                args["offset"] = 1
            with self.subTest(tool=name), self.assertRaisesRegex(ValueError, "Restart"):
                graph.run(self.db, name, expected_generation=token, **args)

    def test_modes_and_generations(self):
        for repo in self.root.iterdir():
            commit(repo, 1700000000)
        workspace = web.Workspace(self.home / "state", demo=False)
        key = workspace.add(self.root, {})["key"]
        path = "orders/api.py"
        api = self.root / path
        api.write_text(api.read_text().replace("order.cancelled", "order.closed"))

        def analyze(mode):
            return workspace.run("change_review", key, args=dict(paths=[path], analysis_mode=mode))["report"]

        self.assertEqual(analyze("before")["impact"]["totals"]["services"], 2)
        self.assertEqual(analyze("proposed")["impact"]["totals"]["services"], 0)
        compare = analyze("compare")
        self.assertEqual(compare["summary"]["services"], 2)
        self.assertEqual(compare["snapshot_info"]["baseline"], compare["base_revisions"])
        self.assertIn("orders/", compare["snapshot_info"]["revisions"])

        def changes(report):
            return [(c["category"], c["target"]) for c in report["changes"]]

        self.assertEqual(
            changes(compare),
            [("removed_publisher", "topic:order.cancelled"), ("added_publisher", "topic:order.closed")],
        )
        old = workspace.run("index_status", key)["generation"]
        workspace.run("refresh", key)
        workspace.run("refresh", key)
        with self.assertRaisesRegex(ValueError, "Restart"):
            workspace.run("browse", key, args=dict(view="files", offset=25, _generation=old))
        with closing(sqlite3.connect(workspace.home / (key + ".sqlite"))) as db:

            def query():
                return graph.run(db, "review_change", paths=[path], analysis_mode="compare")

            indexed = query()
            self.assertEqual(changes(indexed), changes(compare))
            self.assertEqual(indexed["snapshot_info"]["baseline"]["generation"], old)
            self.assertEqual(indexed["summary"]["prior_callers"], 2)
            self.assertEqual(indexed["removed_contracts"][0]["quality"], "Stale")
            with self.assertRaisesRegex(ValueError, "Restart"):
                graph.run(db, "list_files", offset=1, expected_generation=old)
            graph.restrict(db, ["orders"])
            restricted = query()
            self.assertIn("baseline_unavailable", restricted["gaps"])
            self.assertNotIn("shipping/", str(restricted))
            self.assertNotIn("order.cancelled", str(restricted))
            self.assertFalse(restricted["snapshot_info"]["revisions"])

    def test_review_profile(self):
        engine.index(self.db, self.root, code=True)

        def dispatch(name, **kwargs):
            return engine.dispatch(self.db, request(1, name, **kwargs), review_tools=True)

        listing = engine.dispatch(
            self.db, {"jsonrpc": "2.0", "method": "tools/list", "id": 0}, review_tools=True
        )
        self.assertEqual(len(listing["result"]["tools"]), 8)
        self.assertIn("error", dispatch("list_files"))

        def call(name, **kwargs):
            data = dispatch(name, **kwargs)["result"]
            self.assertNotIn("isError", data)
            return json.loads(data["content"][0]["text"])

        args = dict(requirement="Allow partial order cancellation", conditions=["paid", "before_dispatch"])
        report = call("review_change", **args)
        self.assertEqual(report["summary"]["state"], "BLOCKED")
        self.assertTrue(report["derived_paths"])
        self.assertEqual(report["paths"], ["orders/api.py"])
        self.assertEqual(report["related_policies"][0]["quality"], "Declared")
        self.assertEqual(call("check_policy", **args)["assessment"], "blocked")
        self.assertFalse(call("suggest_tests", paths=report["paths"])["executed"])
        self.assertTrue(
            call(
                "explain_dependency", node="topic:order.cancelled", end="python:warehouse/release.py.release"
            )["path_found"]
        )
        self.assertIn("no_mapped_implementation", call("review_change", requirement="Unknown XYZZY")["gaps"])
        graph.restrict(self.db, ["orders"])
        self.assertNotIn("partners/", str(call("review_change", **args)))

    def test_evidence_sampling_and_declared_commands(self):
        (self.root / "orders/package.json").write_text('{"scripts":{"test":"private-runner"}}')
        for n in range(6):
            (self.root / f"shipping/sub{n}.py").write_text((self.root / "shipping/listener.py").read_text())
        engine.index(self.db, self.root, code=True)
        report = graph.run(self.db, "review_change", paths=["orders/api.py"])
        group = next(g for g in report["impact"]["groups"] if g["service"] == "shipping")
        self.assertEqual(group["citations"], dict(total=7, shown=3, omitted=4, sampled=True))
        self.assertTrue(
            all(
                e["quality"] == "Inferred" and "topic:order.cancelled" in e["chain"]
                for e in group["evidence"]
            )
        )
        self.assertEqual(report["test_commands"][0]["command"], "npm test")
        self.assertNotIn("private-runner", str(report))
        self.assertEqual(evidence.quality("go_calls", "x"), "Compiler-resolved")
        self.assertEqual(evidence.quality("go_calls", "unresolved:x"), "Unresolved")
        self.assertEqual(evidence.quality("observed_call", "x"), "Observed")

    def test_proposals(self):
        engine.index(self.db, self.root)
        for action, node, replacement, gap in (
            (
                "rename_event",
                "topic:order.cancelled",
                "topic:order.closed",
                "delivery_and_payload_compatibility",
            ),
            ("change_return", "python:orders/api.py.cancel_order", "str", "caller_type_compatibility"),
            ("split_service", "service:orders", "billing", "new_service_boundaries_and_traffic"),
            ("remove_column", "table:orders", "id", "column_level_usage"),
            ("upgrade_library", "pypi:demo", "2.0", "version_and_binary_compatibility"),
        ):
            report = graph.run(
                self.db, "simulate_proposal", operation=action, node=node, replacement=replacement
            )
            self.assertIn(gap, report["gaps"])
            if action == "rename_event":
                self.assertEqual(report["impact"]["totals"]["services"], 2)
                self.assertEqual(
                    [r["status"] for r in report["details"]["subscriptions"]], ["replacement_not_seen"] * 2
                )
            if action in {"upgrade_library", "remove_column"}:
                self.assertEqual(report["status"], "unknown")
        self.assertIn(
            "providers",
            graph.run(self.db, "simulate_proposal", operation="remove", node="topic:order.cancelled"),
        )

    def test_quick_page_parity(self):
        engine.index(self.db, self.root, code=True)
        with self.db:
            self.db.executemany(
                "INSERT INTO files VALUES(?,?,NULL)", ((f"src/Ä{i}.py", str(i)) for i in range(5001))
            )
            self.db.execute("INSERT INTO history VALUES('src/Ä10.py','a',1700000000,NULL)")
        for filters in [
            {},
            {"query": "ä10"},
            {"sort": "path", "query": "src/"},
            {"folder": "src/", "query": "ä1"},
            {"folder": "."},
            {"folder": "src*"},
            {"folder": "orders", "sort": "path"},
        ]:

            def query(**opts):
                return dashboard_browse.browse(self.db, web.LINKS, "files", dict(filters, **opts))

            quick = query()
            full = query(details="all")
            self.assertTrue(quick["deferred"])
            for field in ("items", "next_offset", "total", "files", "history_start"):
                self.assertEqual(quick[field], full[field])

    def test_pr_delivery(self):
        sha = "a" * 40
        report = dict(
            head_revisions={"": sha},
            changed_files=1,
            services=[],
            teams=[],
            incomplete=[],
            unowned=["private-name"],
            graph_parse_errors=0,
            changed_parse_errors=[],
            unresolved_calls=1,
            compiler_gaps=0,
        )
        for gate, outcome in ((True, "failure"), (False, "neutral")):
            call = Mock()
            ci_publish.check(call, "https://example.invalid", "owner/repo", "fixture", report, gate)
            body = call.call_args.args[3]
            self.assertEqual(body["conclusion"], outcome)
            self.assertNotIn("private-name", str(body))
        for user, method in ((7, "PUT"), (8, "POST")):
            call = Mock(
                side_effect=[
                    {"id": 7},
                    [dict(author=dict(id=user), id=33, body=ci_publish.NOTE)],
                    dict(diff_refs=dict(head_sha=sha)),
                    {},
                ]
            )
            ci_publish.merge_note(call, "https://example.invalid", "1!3", "fixture", report)
            self.assertEqual(call.call_args.args[1], method)
            self.assertNotIn("private-name", str(call.call_args.args[3]))
        call = Mock(side_effect=[{"id": 7}, [], dict(diff_refs=None)])
        with self.assertRaisesRegex(ValueError, "changed"):
            ci_publish.merge_note(call, "https://example.invalid", "1!3", "fixture", report)
        self.assertEqual(call.call_count, 3)
        self.assertIn(
            sha + "/a%20b.py#L5",
            ci_publish.link(
                "https://example.invalid/org/repo", dict(path="a b.py", line=5, side="head"), report
            ),
        )

    def test_synthetic_study_protocol_only(self):
        labels, trials = [], []
        for kind in benchmark_study.SCENARIOS:
            for i in range(5):
                key = kind + str(i)
                affected = [] if kind == "control" else ["private-service"]
                labels.append(
                    json.dumps(
                        dict(
                            case=key,
                            scenario=kind,
                            independent=True,
                            affected=affected,
                            unsafe=bool(affected),
                        )
                    )
                )
                for w in benchmark_study.WORKFLOWS:
                    trials.append(
                        json.dumps(
                            dict(
                                case=key,
                                workflow=w,
                                found=affected if w == "full" else [],
                                assured_safe=w == "agent",
                                seconds=60,
                                first_verified_seconds=10 if w == "full" and affected else None,
                                tools=2,
                                tokens=10,
                            )
                        )
                    )
        score = benchmark_study.score(labels, trials)
        self.assertEqual(score["workflows"]["full"]["changes_with_additional_verified_components"], 25)
        self.assertEqual(score["workflows"]["agent"]["false_assurances"], 25)
        self.assertNotIn("private-service", str(score))
        for incomplete in [trials[:-1], trials + trials[:1]]:
            with self.assertRaises(ValueError):
                benchmark_study.score(labels, incomplete)
