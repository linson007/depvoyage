"""Private advisory reviews for developer workspaces and synchronized query hosts."""

import json
import re
from datetime import datetime, timezone

from depvoyage import dashboard_views, graph, json_util, worktrees
from depvoyage.assessment import ReviewReport, parse_warning
from depvoyage.pr_report import code


def expectations(content):
    data = json.loads(content, object_pairs_hook=json_util.unique)
    if not isinstance(data, dict) or set(data) != {"environment", "repositories", "max_sync_age_seconds"}:
        raise ValueError("Expected environment, repositories and max_sync_age_seconds")
    age = data["max_sync_age_seconds"]
    if type(age) is not int or age <= 0 or not isinstance(data["environment"], str):
        raise ValueError("Use a positive sync age in seconds and a string environment")
    repos = data["repositories"]
    if not isinstance(repos, dict) or not repos:
        raise ValueError("Supply at least one expected repository")
    for name, revision in repos.items():
        if (
            not re.fullmatch(r"[A-Za-z0-9_][\w.-]{0,99}", name)
            or not isinstance(revision, str)
            or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", revision)
        ):
            raise ValueError("Expected a repository name and full lowercase Git revision")
    return data


def publication_review(db, content):
    if db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone():
        raise ValueError("Enterprise review requires an unrestricted operator connection")
    policy = expectations(content)
    snapshot = dashboard_views.freshness(db)
    if not snapshot["synced"] or snapshot["environment"] != policy["environment"]:
        raise ValueError("Use a synchronized hub graph for the expected environment")
    synced = datetime.fromisoformat(snapshot["synced"])
    if synced.tzinfo is None:
        raise ValueError("Missing sync time zone")
    age = (datetime.now(timezone.utc) - synced).total_seconds()
    indexed = {r["name"]: r for r in snapshot["repositories"]}
    expected = policy["repositories"]
    counts = {
        name: (files, errors)
        for name, files, errors in db.execute(
            """SELECT substr(path, 1, instr(path, '/') - 1), count(*), sum(error IS NOT NULL)
               FROM files WHERE path NOT GLOB '@*' GROUP BY 1"""
        )
    }
    rows = []
    for name in sorted(indexed.keys() | expected.keys()):
        row = indexed.get(name, {})
        revision = row.get("revision")
        files, errors = counts.get(name, (0, 0))
        status = row.get("status", "missing")
        if name not in expected:
            status = "unlisted"
        elif status == "indexed" and not files:
            status = "empty"
        elif status == "indexed":
            status = "matched" if revision == expected[name] else "revision_mismatch"
        rows.append(
            dict(
                repository=name,
                expected=expected.get(name),
                actual=revision,
                status=status,
                files=files,
                parse_errors=errors,
                publication_status=row.get("status", "missing"),
            )
        )
    return dict(
        environment=snapshot["environment"],
        sequence=snapshot["sequence"],
        synced=snapshot["synced"],
        max_sync_age_seconds=policy["max_sync_age_seconds"],
        sync_status="future" if age < 0 else "expired" if age > policy["max_sync_age_seconds"] else "current",
        repositories=rows,
    )


def build(db, paths, expect=None, *, root=None) -> ReviewReport:
    publication = publication_review(db, expect) if expect is not None else None
    impact = graph.run(db, "impact_summary", paths=paths, limit=200)
    gaps = list(impact["analysis"]["warnings"])
    if impact["totals"]["unowned_services"]:
        gaps.append("missing_owners")
    if impact["next_offset"] is not None:
        gaps.append("more_services")
    if publication:
        if publication["sync_status"] != "current":
            gaps.append("check_sync_time")
        if any(r["status"] != "matched" for r in publication["repositories"]):
            gaps.append("check_publications")
    report = ReviewReport(
        removed_contracts=impact.get("removed_contracts", []),
        product="Enterprise" if publication else "Team",
        advisory=True,
        paths=sorted(set(paths)),
        gaps=gaps,
        impact=impact,
        publication=publication,
        skipped=graph.skipped_inputs(db),
    )
    if root is not None:
        if (
            expect is not None
            or db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone()
        ):
            raise ValueError("Disk checks require a private managed workspace")
        snapshot = dashboard_views.review_snapshot(db, root, report["paths"])
        report["snapshot"] = snapshot
        changed = any(item["state"] != "unchanged" for item in snapshot["files"])
        if snapshot["files"]:
            impact["analysis"]["working_tree"] = (
                "changed_or_unavailable" if changed else "selected_files_checked"
            )
        if changed:
            gaps.append("working_tree_changed")
            impact["analysis"]["warnings"].append("working_tree_changed")
            impact["analysis"]["evidence"] = "limited"
    report["snapshot_info"] = info = impact["snapshot_info"]
    info.update(
        working_tree=impact["analysis"]["working_tree"],
        limitations=list(dict.fromkeys(info["limitations"] + gaps)),
    )
    return report


def compare_baseline(db, report: ReviewReport, content) -> None:
    """Compare saved local checkout commits with a scoped portal export, without network access."""
    if db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone():
        raise ValueError("Compare a baseline only in a private workspace")
    data = json.loads(content, object_pairs_hook=json_util.unique)
    if (
        not isinstance(data, dict)
        or set(data) != {"version", "environment", "repositories"}
        or type(data["version"]) is not int
    ):
        raise ValueError("Expected a shared review baseline")
    expectations(
        json.dumps(
            dict(repositories=data["repositories"], environment=data["environment"], max_sync_age_seconds=1)
        )
    )
    local = {}
    for name, tree in worktrees.load(db).items():
        active = tree["active"]
        if active:
            local[name] = tree["members"][active]["commit"]
    rows = []
    for name in sorted(local.keys() | data["repositories"].keys()):
        expected = data["repositories"].get(name)
        actual = local.get(name)
        status = (
            "unlisted"
            if not expected
            else "unavailable"
            if not actual
            else "matched"
            if expected == actual
            else "different"
        )
        rows.append(dict(repository=name, expected=expected, local=actual, status=status))
    if any(r["status"] != "matched" for r in rows):
        report["gaps"].append("baseline_differences")
    report["snapshot_info"]["baseline"] = data
    report["baseline"] = dict(version=data["version"], environment=data["environment"], repositories=rows)


def names(values):
    return ", ".join(map(code, values)) or "none found"


def markdown(report: ReviewReport, *, provenance=False, scope_note=None, choices=None) -> str:
    impact = report["impact"]
    totals = impact["totals"]
    lines = [
        f"# DepVoyage {report['product']} change review",
        "",
        (
            "**Private advisory draft.** Verify citations and access before sharing. "
            "Visible dependencies cannot establish release safety."
        ),
        "",
        f"Changed paths: {names(report['paths'])}",
        "",
        f"Changed services: {names(impact['changed_services'])}  ",
        f"Owners: {names(impact['changed_owners'])}",
        "",
        "## Coverage",
        "",
        f"- Review flags: {names(report['gaps'])}",
        f"- Unknown paths: {names(impact['unknown_paths'])}",
        f"- Parse errors in scope: {impact['parse_errors']['in_scope']}, elsewhere: {impact['parse_errors']['elsewhere']}",
        f"- Unresolved calls across visible services: {impact['unresolved_calls']['total']}",
        f"- Other affected services without owners: {totals['unowned_services']}",
    ]
    analysis = impact["analysis"]
    snapshot = report.get("snapshot")
    if scope_note:
        notes = [scope_note]
    elif snapshot and snapshot["files"]:
        notes = [
            f"Indexed evidence · {code(snapshot['indexed'])} · selected indexed files checked at draft time."
        ]
        for item in snapshot["files"]:
            if provenance:
                values = [item[k] for k in ("path", "indexed", "branch", "commit", "digest")]
                notes.append("Indexed · " + " · ".join(code(v) for v in values if v))
            if item["state"] != "unchanged":
                notes.append(
                    f"WARNING · {item['state']} since indexing or inaccessible · " + code(item["path"])
                )
    else:
        notes = [
            f"Indexed evidence · {code(analysis['indexed_at'] or 'time unknown')} · working tree unchecked."
        ]
    if info := report.get("snapshot_info"):
        notes.append(f"Snapshot {code(info['generation'] or 'unknown')}")
    failures = sum(impact["parse_errors"].values())
    if failures:
        notes.append(parse_warning(failures))
    lines[2:2] = [*("> " + line + "  " for line in notes), ""]
    lines.append(f"- Enabled compilers recorded by the index: {names(analysis['enabled_compilers'])}")
    lines.append(f"- Compiler gaps in visible files: {analysis['compiler_gaps']}")
    skipped = report["skipped"]
    if skipped is not None:
        lines.append(
            f"- Skipped folders: {sum(skipped['folders'].values())}, unsupported files: {skipped['unsupported_files']}"
        )
    else:
        lines.append("- Skipped input counts unavailable")
    if "baseline" in report:
        base = report["baseline"]
        lines += [
            "",
            "## Shared baseline",
            "",
            f"Policy {base['version']} · {code(base['environment'] or 'default')}",
            "Local commits are from the last refresh. Working tree edits can differ.",
            "",
        ]
        for row in base["repositories"]:
            lines.append(
                f"- {code(row['repository'])} · {row['status']} · local {code(row['local'] or '—')} · expected {code(row['expected'] or '—')}"
            )
    pub = report["publication"]
    if pub:
        lines += [
            "",
            "## Repository revisions",
            "",
            f"Environment: {code(pub['environment'] or 'default')} · Sequence: {code(pub['sequence'])}  ",
            f"Last sync: {code(pub['synced'])} ({pub['sync_status']}, limit {pub['max_sync_age_seconds']}s)",
            "",
            "| Repository | Status | Publication | Files | Parse errors | Expected | Indexed |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
        for row in pub["repositories"]:
            lines.append(
                "| "
                + " | ".join(
                    code(row[key] if row[key] is not None else "—")
                    for key in (
                        "repository",
                        "status",
                        "publication_status",
                        "files",
                        "parse_errors",
                        "expected",
                        "actual",
                    )
                )
                + " |"
            )

    def optional(text, kind):
        # Only structured evidence and tests may be removed from a draft.
        if choices is not None:
            choices.append({"line": len(lines), "kind": kind})
        lines.append(text)

    def citations(rows, counts):
        if counts and counts["omitted"]:
            lines.append(
                f"Sampled {counts['shown']} of {counts['total']} citations · {counts['omitted']} omitted."
            )
        for row in rows:
            location = str(row["path"]) + ":" + str(row["line"])
            optional(
                f"- {code(location)} · {code(row['relation'])} · {row.get('quality', 'Unresolved')}",
                "citation",
            )

    lines += [
        "",
        "Current snapshot only for live totals. Previous evidence is limited. Compare revisions to check removals.",
    ]
    if report.get("removed_contracts"):
        lines += ["", "## Previously indexed contracts missing from these files", ""]
        for item in report["removed_contracts"]:
            lines.append(
                f"- {code(item['target'])} at {code(item['path'] + ':' + str(item['line']))} · prior index {code(item['indexed_at'])}"
            )
            for caller in item["callers"]:
                lines.append(
                    f"  - Previous caller {code(caller['service'])} · {code(caller['path'] + ':' + str(caller['line']))} · {names(caller['owners'])}"
                )
        lines.append("Check for moves and verify previous callers separately.")
    lines += ["", "## Evidence within changed services", ""]
    citations(impact["own_service_evidence"], impact.get("own_citations"))
    if not impact["own_service_evidence"]:
        lines.append("No local citations found.")
    lines += ["", f"## Other affected services ({totals['services']})", ""]
    for group in impact["groups"]:
        lines += [f"### {code(group['service'])}", "", f"Owners: {names(group['owners'])}", ""]
        citations(group["evidence"], group.get("citations"))
        lines.append("")
    if not impact["groups"]:
        lines.append("No other visible service found.")
    if impact["next_offset"] is not None:
        generation = impact["analysis"].get("generation")
        if generation:
            lines.append(
                f"Continue with `impact_summary` at offset {impact['next_offset']} "
                f"using `expected_generation` {code(generation)}. Restart if the snapshot changes."
            )
        else:
            lines.append("More results available. Refresh and restart the review to verify page consistency.")
    lines += ["", "## Suggested tests", "", "No tests were run.", ""]
    tests = impact.get("tests", {})
    for test in tests.get("candidates", []):
        optional(f"- [ ] {code(test['path'])} · {code(test['reason'])}", "test")
    if not tests.get("candidates"):
        lines.append("No candidates found. Confirm coverage with the owners.")
    if tests.get("truncated"):
        lines.append("More test candidates exist.")
    return "\n".join(lines)
