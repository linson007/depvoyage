"""Application services for indexed review, saved contract comparisons and agent tools."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from depvoyage import change_evidence, evidence
from depvoyage.review_guidance import applicability, commands, guidance, mapping_suggestions
from depvoyage.relations import ADDED, REMOVED


def capture(db, stage, metadata, reset):
    """Keep one bounded pre-edit generation. Never mix two refreshes."""
    if stage is None:
        db.execute("DROP TABLE IF EXISTS review_baseline")
        return
    db.execute("CREATE TABLE IF NOT EXISTS review_baseline(path TEXT PRIMARY KEY,body TEXT)")
    if reset or stage.touched:
        db.execute("DELETE FROM review_baseline")
    if reset or not stage.touched:
        return
    from depvoyage import review

    remaining = 2000
    routes = None
    for path in sorted(stage.touched)[:100]:
        stage.job.check()
        row = db.execute("SELECT digest,error FROM files WHERE path=?", (path,)).fetchone()
        facts = review.facts(db, path)
        if len(facts) > remaining:
            continue
        if routes is None and any(rel == "handles" for _, rel, _ in facts):
            routes = review.unique_routes(db, set(stage.touched))
        body = dict(
            generation=metadata.get("generation"),
            indexed_at=metadata.get("refreshed_at"),
            digest=row[0] if row else None,
            error=bool(row and row[1]),
            facts=[[*key, line] for key, line in facts.items()],
            routes=[
                [target, line, routes[path, target, line]]
                for (_, rel, target), line in facts.items()
                if rel == "handles" and routes and (path, target, line) in routes
            ],
        )
        db.execute("INSERT INTO review_baseline VALUES(?,?)", (path, json.dumps(body)))
        remaining -= len(facts)
    return routes


def differences(path, before, after, base_digest, head_digest):
    from depvoyage import review

    for category, (src, rel, dst), side, line in review.candidates(before, after):
        yield dict(
            category=category,
            path=path,
            line=line,
            side=side,
            digest=base_digest if side == "base" else head_digest,
            source=src,
            relation=rel,
            target=dst,
            quality=evidence.quality(rel, dst),
        )
    # Include additions to removal-only contracts without changing the PR gate.
    for src, rel, dst in sorted(after.keys() - before.keys()):
        if rel in REMOVED and rel not in ADDED and not any(r == rel and t == dst for _, r, t in before):
            yield dict(
                category=REMOVED[rel].replace("removed_", "added_"),
                path=path,
                line=after[src, rel, dst],
                side="head",
                digest=head_digest,
                source=src,
                relation=rel,
                target=dst,
                quality=evidence.quality(rel, dst),
            )


def compare_saved(db, result):
    from depvoyage import review

    available = (
        not change_evidence.restricted(db)
        and db.execute("SELECT 1 FROM sqlite_master WHERE name='review_baseline'").fetchone()
    )
    changes, missing = [], []
    baseline = None
    routes = {}
    for path in result["paths"]:
        row = available and db.execute("SELECT body FROM review_baseline WHERE path=?", (path,)).fetchone()
        current = db.execute("SELECT digest,error FROM files WHERE path=?", (path,)).fetchone()
        if not row or (current and current[1]):
            missing.append(path)
            continue
        old = json.loads(row[0])
        if old["error"] or not old["generation"]:
            missing.append(path)
            continue
        baseline = {k: old[k] for k in ("generation", "indexed_at")}
        before = {(a, r, b): n for a, r, b, n in old["facts"]}
        routes.update({(path, dst, n): key for dst, n, key in old.get("routes", [])})
        changes.extend(
            differences(path, before, review.facts(db, path), old["digest"], current and current[0])
        )
    moves = review.reconcile_routes(routes, db, changes)
    result.update(
        changes=changes[:200], route_moves=moves[:200], uncompared_paths=missing, comparison_baseline=baseline
    )
    if missing or not baseline:
        result["gaps"].append("baseline_unavailable")
    if len(changes) > 200 or len(moves) > 200:
        result["gaps"].append("changes_truncated")


def decision(result: dict[str, Any]) -> dict[str, Any]:
    impact = result["impact"]
    sides = [impact] + ([result["before"]] if result.get("before") else [])
    services = {row["root"] for side in sides for row in side["groups"]}
    teams = {owner for side in sides for row in side["groups"] for owner in row["owners"]}
    tests = {test["path"] for side in sides for test in side.get("tests", {}).get("candidates", [])}
    checks = result.get("policy", {}).get("checks", [])
    blockers = [r["endpoint"] for r in checks if r["status"] in ("blocked", "conflict")]
    unknowns = [r["endpoint"] for r in checks if r["status"] in ("unknown", "expired")]
    prior = [site for row in result.get("removed_contracts", []) for site in row["callers"]]
    return dict(
        paths=len(result["paths"]),
        services=len(services),
        teams=len(teams),
        prior_callers=len(prior),
        related_policies=len(result.get("related_policies", [])),
        blockers=blockers,
        tests=sorted(tests),
        unknowns=unknowns,
        gaps=list(dict.fromkeys(result["gaps"])),
        policy_checked=bool(result.get("policy")),
        partial=any(s["next_offset"] is not None for s in sides),
        state="BLOCKED" if blockers else "UNKNOWN" if unknowns or result["gaps"] else "REVIEW",
    )


def explain_dependency(db, node, end, depth=8):
    from depvoyage.graph import find_path

    return find_path(db, node, end, depth)


def suggest_tests(db, paths):
    from depvoyage import change_report

    result = change_report.build(db, paths)
    return dict(
        tests=result["impact"].get("tests", {}),
        gaps=result["gaps"],
        test_commands=list(commands(db, paths)),
        executed=False,
    )


def check_policy(db, requirement, conditions=()):
    from depvoyage.planning import plan_business_change

    return plan_business_change(db, requirement, conditions, mode="native")


def simulate_proposal(
    db: sqlite3.Connection, operation: str, node: str, replacement: str | None = None
) -> dict[str, Any]:
    from depvoyage import graph, removal

    kinds = {
        "remove": tuple(removal.DECLARATIONS),
        "rename_event": ("topic",),
        "change_return": (
            "python",
            "java",
            "ts",
            "typescript",
            "javascript",
            "kotlin",
            "go",
            "symbol",
            "field",
        ),
        "upgrade_library": ("npm", "pypi", "maven", "gomod"),
        "remove_column": ("table",),
        "split_service": ("service",),
    }
    kind, _, name = node.partition(":")
    if kind not in kinds[operation] or not name or (operation != "remove" and not replacement):
        raise ValueError("Choose an exact node of the proposed kind and specify a replacement or column.")
    if operation == "remove":
        result = removal.preview(db, node, 8, [])
        result["gaps"].remove("outside_requirement_evidence")
        return result
    result = graph.run(
        db, "impact_summary", **({"service": name} if operation == "split_service" else {"node": node})
    )
    missing = {
        "rename_event": "delivery_and_payload_compatibility",
        "upgrade_library": "version_and_binary_compatibility",
        "change_return": "caller_type_compatibility",
        "remove_column": "column_level_usage",
        "split_service": "new_service_boundaries_and_traffic",
    }
    gaps = [*result["analysis"]["warnings"], missing[operation]]
    if result["next_offset"] is not None:
        gaps.append("more_consumers")
    details = {}
    if operation == "upgrade_library":
        declarations = graph.run(db, "package_usage", package=node)
        details["declarations"] = declarations
        details["version_comparison"] = [
            dict(
                path=row["path"],
                line=row["line"],
                declared=row["version"],
                comparison="unspecified"
                if not row["version"]
                else "same_text"
                if row["version"] == replacement
                else "different_text",
            )
            for row in declarations["usage"]
        ]
        if declarations["next_offset"] is not None:
            gaps.append("more_declarations")
    if operation == "change_return":
        details["type_checks"] = graph.run(db, "simulate_change", node=node, new_type=replacement)
    if operation == "remove_column":
        details["table_references"] = graph.run(db, "references", node=node)
    if operation == "split_service":
        details["boundary_evidence"] = graph.run(db, "references", node=node)
    if operation == "rename_event":
        if (
            not replacement
            or not replacement.startswith("topic:")
            or len(replacement) <= 6
            or replacement == node
        ):
            raise ValueError("Choose a different topic: replacement.")
        # Match exact visible consumer identities. A second subscription does not prove delivery.
        listeners = db.execute(
            """
            SELECT DISTINCT e.path,e.line,f.digest,e.src,EXISTS(
                SELECT 1 FROM edges AS other WHERE other.rel='consumes'
                  AND other.src=e.src AND other.path=e.path AND other.dst=?
            ) FROM edges AS e JOIN files AS f ON e.path=f.path
            WHERE e.rel='consumes' AND e.dst=? ORDER BY e.path,e.line,e.src LIMIT 101""",
            (replacement, node),
        ).fetchall()
        details["subscriptions"] = [
            dict(
                path=path,
                line=line,
                digest=digest,
                consumer=src,
                status="both_topics" if matched else "replacement_not_seen",
            )
            for path, line, digest, src, matched in listeners[:100]
        ]
        if len(listeners) > 100:
            gaps.append("more_subscriptions")
        details["old_topic"] = graph.run(db, "references", node=node)
        details["new_topic"] = graph.run(db, "references", node=replacement)
        if db.execute("SELECT 1 FROM edges WHERE dst=?", (replacement,)).fetchone():
            gaps.append("replacement_already_in_use")
    return dict(
        operation=operation,
        details=details,
        node=node,
        replacement=replacement,
        impact=result,
        gaps=gaps,
        status="unknown"
        if result.get("unknown_nodes") or result.get("status") == "unknown_start"
        else "review_required",
        scope="Current dependency exposure only. The proposed system has not been executed or type checked.",
    )


def mapped_policies(db, paths, conditions=()):
    """Find explicit links from selected contracts to capabilities. No fuzzy policy enforcement."""
    if not paths:
        return []
    marks = ",".join("?" for _ in paths)
    return [
        dict(
            capability=capability,
            endpoint=endpoint,
            relation=relation,
            path=path,
            line=line,
            digest=digest,
            quality="Declared",
            **applicability(body, conditions),
        )
        for capability, endpoint, relation, path, line, digest, body in db.execute(
            f"""
        WITH RECURSIVE related(node) AS (
          SELECT dst FROM edges WHERE path IN ({marks}) AND rel IN ('handles','publishes','defines_operation')
          UNION SELECT src FROM edges WHERE path IN ({marks}) AND rel='implements'
          UNION SELECT dst FROM edges WHERE path IN ({marks}) AND rel IN ('blocks','supports','alias')
          UNION SELECT src FROM edges JOIN related ON dst=node WHERE rel IN ('implements','alias')
          LIMIT 501)
        SELECT DISTINCT dst,src,rel,path,line,digest,body FROM edges JOIN files USING(path) LEFT JOIN excerpts USING(path,line)
        WHERE rel IN ('blocks','supports') AND dst IN related ORDER BY path,line LIMIT 51""",
            [*paths, *paths, *paths],
        )
    ]


def enrich(db: sqlite3.Connection, report: dict[str, Any], conditions: tuple[str, ...] = ()) -> None:
    paths = report["paths"]
    mappings = mapped_policies(db, paths, conditions)
    report["related_policies"] = mappings[:50]
    if len(mappings) > 50:
        report["gaps"].append("policy_limit")
    suggestions = mapping_suggestions(db, paths)
    report["mapping_suggestions"] = suggestions[:20]
    report["mapping_suggestions_truncated"] = len(suggestions) > 20
    report["test_commands"] = list(commands(db, paths))
    report["warning_actions"] = guidance(report["gaps"])
