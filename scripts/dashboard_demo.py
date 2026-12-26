"""Build the public dashboard from a fresh, isolated Commerce workspace."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import dashboard_catalog, dashboard_search
from depvoyage.change_report import markdown
from depvoyage.web import Workspace


def release_sample(data):
    """Fictional publication and owner decisions around the Commerce staging trace."""
    snapshot = dict(environment="staging", sequence=42, synced="2026-09-21T14:15:00Z")
    registry, publications, repositories = [], [], []
    scenarios = [
        ("orders", "Checkout", "verified", "Contract tests passed in build 118"),
        ("shipping", "Fulfillment", "in progress", "Checking split shipments in build 119"),
        ("warehouse", "Fulfillment", "blocked", "Partial reservations need a new handler"),
        ("partners", "Integrations", "verified", "Carrier policy reviewed in ticket 52"),
    ]
    for i, (name, domain, stage, evidence) in enumerate(scenarios, 1):
        expected = str(i) * 40
        waiting = name == "warehouse"
        actual = "a" * 40 if waiting else expected
        state = "pending" if waiting else "indexed"
        history = [
            dict(stage=stage, evidence=evidence, at="2026-09-21T14:12:00Z", actor=name, current=True),
            dict(
                stage="pending",
                evidence="Review requested",
                at="2026-09-21T13:30:00Z",
                actor=name,
                current=True,
            ),
        ]
        observations = [
            dict(
                artifact=f"{name}-v{i}",
                reference=f"Staging rollout {40 + i}",
                start="2026-09-21T14:00:00Z",
                end="2026-09-21T15:00:00Z",
            )
        ]
        registry.append(
            dict(
                name=name,
                domain=domain,
                owner="team:shop/" + name,
                stage=stage,
                at=history[0]["at"],
                status=state,
                actual=actual,
                revision=expected,
                history=history,
                observations=observations,
            )
        )
        publications.append(
            dict(
                repository=name,
                status=state if waiting else "matched",
                publication_status=state,
                expected=expected,
                actual=actual,
                parse_errors=0,
                files=sum(f["path"].startswith(name + "/") for f in data["files"]),
            )
        )
        repositories.append(
            dict(
                name=name,
                status=state,
                revision=actual,
                target=expected if waiting else None,
                published="2026-09-21T13:20:00Z",
            )
        )
    publication = dict(
        **snapshot, sync_status="current", max_sync_age_seconds=3600, repositories=publications
    )
    for change in data["changes"]:
        change["draft"].pop("choices", None)  # Draft editing is private.
        report = change["draft"]["report"]
        shared = dict(
            report,
            product="Enterprise",
            publication=publication,
            gaps=report["gaps"] + ["check_publications"],
        )
        change["enterprise"] = dict(report=shared, markdown=markdown(shared))
    active = next(c["enterprise"]["report"] for c in data["changes"] if c["paths"] == ["orders/api.py"])
    return dict(
        freshness=dict(**snapshot, mode="hub", refreshed=snapshot["synced"], repositories=repositories),
        policy=dict(
            version=3,
            base="b" * 40,
            head="1" * 40,
            report=active,
            registry=registry,
            decision="hold",
            pending=[r["name"] for r in registry if r["stage"] != "verified"],
            gaps=active["gaps"] + ["consumer_review"],
        ),
    )


def snapshot(home):
    workspace = Workspace(home)
    with closing(sqlite3.connect(home / "demo.sqlite")) as db, db:
        db.execute("UPDATE metadata SET value='commerce-sample' WHERE key='generation'")
        db.execute("UPDATE metadata SET value='2026-09-21T14:15:00Z' WHERE key='refreshed_at'")

    def read(action, **args):
        result = workspace.run(action, args=args)
        if isinstance(result, dict) and result.get("next_offset") is not None:
            raise ValueError(f"Demo exceeds one page for {action}")
        return result

    summary = read("summary", search=True, impact=True, traces=True)
    summary["search"]["regex"] = False
    del summary["mcp"]
    files = read("list_files", limit=25)["files"]
    reviews = {}
    for file in files:
        path = file["path"]
        review = read("file_review", path=path)
        del review["cli"]
        reviews[path] = review

    with closing(sqlite3.connect((home / "demo.sqlite").as_uri() + "?mode=ro", uri=True)) as db:
        catalog = dashboard_catalog.demo_snapshot(db)
        # Only the bundled fictional declarations and telemetry are public.
        manifest_excerpts = {
            "partners/rules.depvoyage.jsonl": dict(
                db.execute(
                    "SELECT line,body FROM excerpts WHERE path='partners/rules.depvoyage.jsonl' ORDER BY line"
                )
            )
        }
        sources = {
            path: dashboard_search.retained_source(db, path)
            for path, _ in dashboard_search.retained_paths(db)
        }

    browse = {view: read("browse", view=view) for view in ("files", "symbols", "links")}
    for section in ("health", "changes", "debt"):
        browse[section] = read("browse", view="health", section=section)
    links = browse["links"]["items"]
    nodes = {row[field] for row in links for field in ("source", "target")}
    symbols = browse["symbols"]["items"]
    nodes.update(node for item in symbols for node in item["candidates"])
    services = read("services")["items"]
    sections = ("services", "files", "architecture", "folders", "guide")
    data = {
        "summary": summary,
        "runtime": read(
            "reconcile",
            node="python:warehouse/release.py.release",
            environment="staging",
            max_age_seconds=3600,
            as_of="2026-09-21T14:15:00Z",
        ),
        "browse": browse,
        "api": catalog,
        "manifest_excerpts": manifest_excerpts,
        "files": files,
        "reviews": reviews,
        "sources": sources,
        "impacts": {node: read("impact_summary", node=node, limit=10) for node in sorted(nodes)},
        "nodes": {node: read("expand_node", node=node) for node in sorted(nodes)},
        "services": services,
        "maps": {s["root"]: read("service_map", root=s["root"]) for s in services},
        "reports": {s: read("components", section=s) for s in sections},
        "incidents": [
            read("diagnose_incident", trace=t["trace"], environment=t["environment"])
            for t in summary["traces"]
        ],
        "plans": [
            read(
                "plan_business_change", requirement="Allow partial order cancellation", conditions=conditions
            )
            for conditions in (["paid", "before_dispatch"], ["paid"], [])
        ],
        "removals": [
            read("plan_business_change", requirement=requirement, conditions=conditions, remove=node)
            for requirement in ("Allow partial order cancellation", "Audit cancellation endpoint")
            for conditions in (["paid", "before_dispatch"], ["paid"], [])
            for node in ("topic:order.cancelled", "route:POST /v1/orders/cancel")
        ],
        "unmapped": [
            read("plan_business_change", requirement="Audit cancellation endpoint", conditions=plan)
            for plan in (["paid", "before_dispatch"], ["paid"], [])
        ],
        "changes": [
            {
                "paths": paths,
                "result": read("impact_summary", paths=paths, limit=10),
                "draft": read("change_review", paths=paths),
            }
            for paths in [[p] for p in reviews] + [["orders/api.py", "shipping/listener.py"]]
        ],
    }
    data["release"] = release_sample(data)
    return data


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        data = json.dumps(snapshot(Path(directory)), separators=(",", ":"))
        if directory in data or str(Path.home()) + "/" in data:
            raise ValueError("Unexpected local path in public demo")
        print(data)
