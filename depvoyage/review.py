"""Operator review of two trusted local snapshots. No comments are posted."""

import argparse
import hashlib
import http.client
import json
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from depvoyage import behavior, compatibility, context, engine, evidence, git_sources, grading
from depvoyage.publish_index import reader
from depvoyage.relations import ADDED, REMOVED
from depvoyage.services import Catalog


def snapshot(db):
    engine.require_current_index(db)
    db.execute("BEGIN")
    files = dict(db.execute("SELECT path,digest FROM files WHERE error IS NULL"))
    errors = dict(db.execute("SELECT path,digest FROM files WHERE error IS NOT NULL"))
    version = db.execute("SELECT value FROM metadata WHERE key='extractors'").fetchone()
    return files, errors, version


def facts(db, path):
    return {
        (a, r, b): line
        for a, r, b, line in db.execute(
            "SELECT src,rel,dst,line FROM edges WHERE path=? ORDER BY line", (path,)
        )
        if r in REMOVED or r in ADDED or r == "declares_type"
    }


def candidates(before, after):
    for key in sorted(before.keys() - after.keys()):
        _a, rel, b = key
        if rel in REMOVED:
            # A method rename on the same endpoint is not an endpoint removal.
            if rel in ("handles", "consumes", "publishes") and any(r == rel and t == b for _, r, t in after):
                continue
            yield REMOVED[rel], key, "base", before[key]
        elif rel == "declares_type":
            for other in sorted(after.keys() - before.keys()):
                if other[:2] == key[:2]:
                    yield "changed_type", other, "head", after[other]
    for key in sorted(after.keys() - before.keys()):
        if key[1] in ADDED:
            yield ADDED[key[1]], key, "head", after[key]


def route_sites(db) -> dict:
    """Key handlers by service boundary and effective verb/path, including scoped duplicates."""
    from depvoyage.spring_links import mounts

    catalog = Catalog(db)
    configured = mounts(db)
    sites = defaultdict(list)
    for path, dst, line in db.execute("SELECT path,dst,line FROM edges WHERE rel='handles'"):
        kind, _, raw = dst.partition(":")
        verb, _, route = raw.partition(" ")
        if kind == "scoped-route" and route.startswith(path + " "):
            route = route[len(path) + 1 :]
        elif kind != "route":
            continue
        module, sep, _ = path.rpartition("src/main/java/")
        if sep and module in configured:
            if configured[module] is None:
                continue
            route = configured[module].prefix + route
        # Traversal permits wildcard matches on partial segments. Contract
        # comparison must retain literal suffixes and parameter constraints.
        normalized = tuple(
            "{}" if re.fullmatch(r"(?:\{\w+\}|<\w+>|:\w+)", part) else part for part in route.split("/")
        )
        key = json.dumps((catalog.root(path), catalog.component_name(path), verb, normalized))
        sites[key].append((path, dst, line))
    return sites


def unique_routes(db, paths) -> dict:
    """Check uniqueness in the whole service before limiting the saved keys to edited paths."""
    return {
        sites[0]: key for key, sites in route_sites(db).items() if len(sites) == 1 and sites[0][0] in paths
    }


def reconcile_routes(before, head, findings) -> list:
    """Reconcile moves in pinned, working, staged and saved comparisons."""
    if not before or not any(row["category"] == "removed_route" for row in findings):
        return []
    after = route_sites(head)
    preserved = {site: after[key][0] for site, key in before.items() if len(after.get(key, ())) == 1}
    retained, moves = [], []
    matched = set()
    for row in findings:
        target = preserved.get((row["path"], row["target"], row["line"]))
        if row["category"] != "removed_route" or not target:
            retained.append(row)
            continue
        matched.add(target)
        if target[0] != row["path"]:
            moves.append(
                {"route": row["target"], "before": row["path"], "after": target[0], "line": target[2]}
            )
    findings[:] = [
        row
        for row in retained
        if row["category"] != "added_route" or (row["path"], row["target"], row["line"]) not in matched
    ]
    return moves


def compare(base, head, report=None, checks=(), *, live=None, guards=False):
    old, old_errors, v = snapshot(base)
    new, new_errors, w = snapshot(head)
    if v != w:
        raise ValueError("Use identical extractor settings for both snapshots")
    errors = sorted(old_errors.keys() | new_errors.keys())
    # Recovered files contribute new facts. Never treat a failed parse as a removal.
    changed = sorted(p for p in old.keys() | new.keys() if old.get(p) != new.get(p) and p not in new_errors)
    if guards and not (context.active(base) and context.active(head)):
        raise ValueError("Guard review requires --code on both snapshots")
    findings = []
    for path in changed:
        if guards:
            findings.extend(behavior.changes(base, head, path, old.get(path), new.get(path)))
        before, after = facts(base, path), facts(head, path)
        for category, (src, rel, dst), side, line in candidates(before, after):
            digest = (old if side == "base" else new)[path]
            findings.append(
                {
                    "category": category,
                    "path": path,
                    "side": side,
                    "line": line,
                    "digest": digest,
                    "base_digest": old.get(path),
                    "head_digest": new.get(path),
                    "source": src,
                    "relation": rel,
                    "target": dst,
                }
            )
    routes = (
        unique_routes(base, set(changed)) if any(r["category"] == "removed_route" for r in findings) else {}
    )
    moves = reconcile_routes(routes, head, findings)
    external = []
    if report is not None:
        for change in report["changes"]:
            path = change["provider_repo"] + "/" + change["provider_file"]
            if path not in changed:
                continue
            consumers = sorted(
                {
                    c["repo"] + "/" + c["file"]
                    for c in change.get("impacted_consumers", [])
                    if c["repo"] + "/" + c["file"] in new
                }
            )
            external.append(
                {
                    "tool": "repowise",
                    "path": path,
                    "category": change["kind"],
                    "contract": change["contract_id"],
                    "exposed_consumers": consumers,
                }
            )
    checks = list(checks)
    failures = []
    if live:
        checks.extend(compatibility.run(base, head, old, new, changed, failures=failures, **live))
    checked = set()
    for check in checks:
        if check["tool"] not in ("oasdiff", "schema_registry") or type(check["compatible"]) is not bool:
            raise ValueError("Expected normalized oasdiff or schema_registry result")
        path = check["path"]
        if (
            path not in changed
            or path in checked
            or check["tool"] != compatibility.tool_for(path)
            or check.get("base_digest") != old.get(path)
            or check.get("head_digest") != new.get(path)
        ):
            raise ValueError("Compatibility check does not match this change")
        checked.add(path)
        external.append(check)
    before_info = evidence.snapshot(base, {"parse_errors": len(old_errors)})
    head_info = evidence.snapshot(
        head, {"parse_errors": len(new_errors), "comparison_baseline": dict(before_info)}
    )
    return {
        "snapshot_info": head_info,
        "base_revisions": dict(base.execute("SELECT prefix,head FROM revisions")),
        "head_revisions": dict(head.execute("SELECT prefix,head FROM revisions")),
        "head_context": [
            {"candidate_index": i, **related}
            for i, item in enumerate(findings)
            if (related := context.review_neighbors(head, item)) is not None
        ],
        "changed": changed,
        "path_coverage": git_sources.path_coverage(base, head, changed),
        "route_moves": moves,
        "parse_errors": errors,
        "resolved_parse_errors": sorted(old_errors.keys() & new.keys()),
        "check_errors": failures,
        "changed_parse_errors": sorted(p for p, digest in new_errors.items() if old_errors.get(p) != digest),
        "candidates": findings,
        "external_checks": external,
        "missing_compatibility_checks": [
            p for p in changed if compatibility.tool_for(p) and p not in checked
        ],
        "incompatible": [e["path"] for e in external if e.get("compatible") is False],
        "scope": "Review candidates only. Verify moves and missing context. External checks require explicit configuration.",
    }


def grade(rows, policy):
    """Reviewers supply independent grades keyed by the exact candidate including its digest."""
    approved = []
    for item in rows:
        rule = grading.rule_for(policy["rules"], item)
        if not rule or rule.get("suppress"):
            continue
        threshold = rule["minimum"]
        if type(threshold) not in (int, float) or not 0 <= threshold <= 1:
            raise ValueError("Invalid review threshold")
        for grade in policy["grades"]:
            if (
                grade["candidate"] == item
                and grade["verdict"] == "verified"
                and type(grade["score"]) in (int, float)
                and threshold <= grade["score"] <= 1
            ):
                approved.append(item)
                break
    return approved


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("base", type=Path)
    parser.add_argument("head", type=Path)
    parser.add_argument(
        "--guards", action="store_true", help="Flag simple comparison changes in retained code"
    )
    parser.add_argument("--pr", type=Path, help="Share PR and expanded ticket text with the approved grader")
    parser.add_argument("--repowise", type=Path)
    parser.add_argument("--checks", type=Path)
    grading_options = parser.add_mutually_exclusive_group()
    grading_options.add_argument("--policy", type=Path)
    grading_options.add_argument("--grader", type=Path, help="Operator-approved shadow model configuration")
    parser.add_argument("--feedback", type=Path, help="Independent feedback labels for category suppression")
    parser.add_argument("--checkouts", type=Path, help="Git root used by both snapshots")
    parser.add_argument(
        "--changed-lines-only",
        action="store_true",
        help="Limit grading to changed Git lines on the cited side. Preserve advisory candidates.",
    )
    parser.add_argument("--oasdiff", type=Path, help="Trusted oasdiff executable")
    parser.add_argument("--registry", help="Operator-approved Schema Registry URL")
    parser.add_argument(
        "--subjects", type=Path, help="JSON mapping of allowed repository paths to registry subjects"
    )
    parser.add_argument(
        "--gate",
        action="store_true",
        help="Exit 1 for incompatibility, 2 for missing checks or new/changed parse errors",
    )
    args = parser.parse_args()
    if args.pr and not args.grader:
        parser.error("--pr requires --grader")
    if bool(args.registry) != bool(args.subjects) or bool(args.checkouts) != bool(
        args.oasdiff or args.registry or args.changed_lines_only
    ):
        parser.error(
            "Pair --registry and --subjects. Supply --checkouts for live checks or --changed-lines-only."
        )
    live = None
    if args.oasdiff or args.registry:
        subjects = json.loads(args.subjects.read_bytes()) if args.subjects else {}
        if not isinstance(subjects, dict):
            parser.error("Expected a subject mapping")
        live = {
            "root": args.checkouts,
            "oasdiff": args.oasdiff,
            "registry": args.registry,
            "subjects": subjects,
        }
    with closing(reader(args.base)) as base, closing(reader(args.head)) as head:
        result = compare(
            base,
            head,
            json.loads(args.repowise.read_bytes()) if args.repowise else None,
            json.loads(args.checks.read_bytes()) if args.checks else [],
            live=live,
            guards=args.guards,
        )
        if args.feedback and not (args.policy or args.grader):
            parser.error("Feedback requires a policy or grader")
        eligible = result["candidates"]
        if args.changed_lines_only:
            result["line_scope"] = behavior.line_scope(base, head, args.checkouts, eligible)
            eligible = [eligible[i] for i in result["line_scope"]["eligible"]]
        if args.policy or args.grader:
            policy = json.loads((args.policy or args.grader).read_bytes())
            if args.pr:
                policy["intent"] = behavior.intent(args.pr)
            if args.feedback:
                policy["rules"] = grading.feedback_rules(
                    policy["rules"],
                    json.loads(args.feedback.read_bytes()),
                    policy.get("min_votes", 10),
                    policy.get("min_useful", 0.5),
                )
            if args.grader:
                configuration = (
                    {"changed_lines_only": True, "policy": policy} if args.changed_lines_only else policy
                )
                result["grader_digest"] = hashlib.sha256(
                    json.dumps(configuration, sort_keys=True).encode()
                ).hexdigest()
                shadow = grading.score(base, head, eligible, policy)
                result["shadow"] = shadow
                policy["grades"] = shadow["grades"]
            result["verified"] = grade(eligible, policy)
            if args.grader:
                result["suggestions"] = grading.select(
                    policy["grades"], result["verified"], policy.get("similarity")
                )
        print(json.dumps(result, indent=2))
        if args.gate:
            if result["incompatible"]:
                raise SystemExit(1)
            if (
                result["check_errors"]
                or result["changed_parse_errors"]
                or result["missing_compatibility_checks"]
            ):
                raise SystemExit(2)


if __name__ == "__main__":
    try:
        main()
    except (
        RecursionError,
        ValueError,
        KeyError,
        TypeError,
        OSError,
        sqlite3.Error,
        subprocess.SubprocessError,
        http.client.HTTPException,
    ) as exc:
        print(
            f"Review unavailable ({type(exc).__name__}). Check snapshots, policy and configured services.",
            file=sys.stderr,
        )
        raise SystemExit(2) from None
