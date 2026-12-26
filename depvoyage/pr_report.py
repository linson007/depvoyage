"""Summarize which services and teams a pull request can affect. Post only on request."""

import argparse
import http.client
import json
import os
import re
import sqlite3
import sys
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage import ci_publish, ci_report, review
from depvoyage.assessment import parse_warning
from depvoyage.impact import node_pages, path_nodes, traverse
from depvoyage.test_selection import exclude_from_package, java_tests
from depvoyage.publish_index import reader
from depvoyage.services import Catalog

MARKER = "<!-- depvoyage-impact -->"
CONTRACTS = (
    "topic:",
    "route:",
    "scoped-route:",
    "service-http:",
    "grpc:",
    "graphql:",
    "table:",
    "npm:",
    "pypi:",
    "maven:",
    "gomod:",
    "operation:",
    "avro:",
    "symbol:",
)
BATCH = 100
MAX_NODES = 5000
MAX_SERVICES = 5000


def contracts(db, changed):
    """Follow callers inside the repository until they reach something other teams use."""
    seen, _, reasons = traverse(db, sorted(path_nodes(db, changed)), 8, Catalog(db))
    providers = {
        node
        for (node,) in db.execute(
            "SELECT src FROM edges WHERE rel IN ('handles','publishes') UNION SELECT dst FROM edges "
            "WHERE rel IN ('http_handler','spring_handler','go_http_handler','grpc_handler','grpc_go_handler')"
        )
    }
    # The shared graph knows which published symbols each changed file defines.
    annotated = java_tests(db)
    files = {"file:" + path for path in changed if not exclude_from_package(path, annotated)}
    return {node for node in seen if node.startswith(CONTRACTS) or node in providers} | files, reasons


def request(url, method, path, body=None, headers=None):
    """Use HTTPS, except on loopback. Never follow a redirect with a credential."""
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if (
        parts.scheme != "https"
        and not (parts.scheme == "http" and local)
        or parts.username
        or not parts.hostname
    ):
        raise ValueError("Use an HTTPS endpoint")
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    with closing(kind(parts.hostname, parts.port, timeout=60)) as connection:
        data = json.dumps(body).encode() if body is not None else None
        connection.request(method, parts.path.rstrip("/") + path, data, headers or {})
        response = connection.getresponse()
        content = response.read(16 * 1024 * 1024)
    if not 200 <= response.status < 300:
        raise ValueError(f"{method} returned HTTP {response.status}")
    return json.loads(content) if content else None


def remote(url, token):
    """Call the MCP gateway with the caller's own grants."""

    def run(**arguments):
        reply = request(
            url,
            "POST",
            "",
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "tools/call",
                "params": {"name": "impact_summary", "arguments": arguments},
            },
            {
                "Authorization": "Bearer " + token,
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
            },
        )
        result = reply.get("result", {})
        if result.get("isError") or not result.get("content"):
            raise ValueError("The shared graph rejected the impact query")
        return json.loads(result["content"][0]["text"])

    run.remote = True
    return run


def impact_pages(run, nodes, detail):
    if isinstance(run, sqlite3.Connection):
        if not run.in_transaction:
            raise ValueError("Local PR pagination requires a single read transaction")
        yield from node_pages(run, nodes, limit=200, **detail)
        return
    offset = 0
    while offset is not None:
        page = run(nodes=nodes, offset=offset, limit=200, **detail)
        following = page["next_offset"]
        if following is not None and (
            type(following) is not int or not offset < following <= offset + min(200, len(page["groups"]))
        ):
            raise ValueError("Invalid impact page offset. Restart the review.")
        yield page
        offset = following


def page_generation(page):
    """Older registries may supply only the analysis token, or neither token."""
    info = page.get("snapshot_info", {})
    analysis = page.get("analysis", {})
    if not isinstance(info, dict) or not isinstance(analysis, dict):
        raise ValueError("Invalid impact snapshot metadata. Restart the review.")
    generation = info.get("generation", analysis.get("generation"))
    if analysis.get("generation", generation) != generation:
        raise ValueError("Impact snapshot changed during review. Retry.")
    if generation is not None and (
        not isinstance(generation, str) or not generation.strip() or len(generation) > 512
    ):
        raise ValueError("Invalid impact snapshot generation. Restart the review.")
    return generation


def dependents(run, nodes, own, *, snapshot=None):
    """Read every page and merge services found through several contracts."""
    services = {}
    notes = set()
    if any(len(node) > 512 for node in nodes):
        notes.add("contract_length")
    nodes = sorted(node for node in nodes if len(node) <= 512)
    if len(nodes) > MAX_NODES:
        notes.add("contract_limit")
        nodes = nodes[:MAX_NODES]
    errors = unresolved = 0
    snapshots = set()
    generations = set()
    requests = 0
    compiler_gaps = 0
    memberships = {}
    # The remote endpoint may run an older registry. Avoid requiring file
    # detail there and explicitly label aggregate-only merges.
    is_remote = getattr(run, "remote", False)
    options = {"detail": "files"} if len(nodes) > BATCH and not is_remote else {}
    for start in range(0, len(nodes), BATCH):
        for page in impact_pages(run, nodes[start : start + BATCH], options):
            generation = page_generation(page)
            # The iterator reads these options again for the next page and batch.
            if is_remote and page.get("snapshot_info", {}).get("generation"):
                options["expected_generation"] = generation
            if snapshot is not None and not snapshot:
                snapshot.update(page.get("snapshot_info", {}))
            notes.update(page["search_incomplete"])
            if page.get("status") == "unknown_start":
                notes.add("unknown_start")
            compiler_gaps = max(compiler_gaps, page.get("analysis", {}).get("compiler_gaps", 0))
            snapshots.add(page.get("analysis", {}).get("indexed_at"))
            requests += 1
            generations.add(generation)
            if requests > 1 and is_remote and None in generations:
                notes.add("unverified_snapshot")
            if len(snapshots) > 1 or len(generations) > 1:
                raise ValueError("Impact snapshot changed during review. Retry.")
            errors = max(errors, sum(page["parse_errors"].values()))
            unresolved = max(unresolved, page["unresolved_calls"]["total"])
            for group in page["groups"]:
                if group["root"] in own:
                    continue
                root = group["root"]
                group = dict(group)
                paths = group.pop("member_paths", None)
                if root not in services:
                    if len(services) >= MAX_SERVICES:
                        notes.add("service_limit")
                        continue
                    services[root] = dict(group)
                    memberships[root] = set(paths) if paths is not None else None
                    continue
                entry = services[root]
                if group["hops"] < entry["hops"]:
                    entry.update(hops=group["hops"], evidence=group["evidence"])
                entry["owners"] = sorted(set(entry["owners"]) | set(group["owners"]))
                entry["relations"] = sorted(set(entry["relations"]) | set(group["relations"]))
                if paths is not None and memberships[root] is not None:
                    memberships[root].update(paths)
                    entry["files"] = len(memberships[root])
                else:
                    memberships[root] = None
                    entry["files"] = max(entry["files"], group["files"])
                    entry["files_lower_bound"] = True
            if len(services) >= MAX_SERVICES and page["next_offset"] is not None:
                notes.add("service_limit")
                break
    ordered = sorted(services.values(), key=lambda g: (g["hops"], g["service"], g["root"]))
    return (
        ordered,
        sorted(notes),
        errors,
        unresolved,
        next(iter(snapshots), None),
        compiler_gaps,
    )


def build(base, head, run) -> dict:
    """Compare two snapshots, then ask the shared graph who uses the touched contracts."""
    comparison = review.compare(base, head)
    changed = comparison["changed"]
    before, first = contracts(base, changed)
    after, second = contracts(head, changed)
    catalog = Catalog(head)
    own = {catalog.root(path) for path in changed}
    graph_snapshot: dict = {}
    services, notes, errors, unresolved, indexed, compiler_gaps = dependents(
        run, before | after, own, snapshot=graph_snapshot
    )
    coverage = comparison["path_coverage"]
    if coverage and coverage["omitted"]:
        notes.append("unreviewed_paths")
    elif coverage is None and (comparison["base_revisions"] or comparison["head_revisions"]):
        notes.append("unverified_paths")
    return {
        "path_coverage": coverage,
        "snapshot_info": comparison["snapshot_info"],
        "graph_snapshot": graph_snapshot or None,
        "base_revisions": comparison["base_revisions"],
        "head_revisions": comparison["head_revisions"],
        "suggested_reviewers": sorted(
            {o for p in changed for o in catalog.owners(p)[0]}
            | {o for group in services for o in group["owners"]}
        ),
        "changed_contracts": dict(
            added=sorted(n for n in after - before if not n.startswith("file:")),
            removed=sorted(n for n in before - after if not n.startswith("file:")),
        ),
        "changed_files": len(changed),
        "contracts": sorted(n for n in before | after if not n.startswith("file:")),
        "candidates": comparison["candidates"],
        "route_moves": comparison["route_moves"],
        "changed_parse_errors": comparison["changed_parse_errors"],
        "services": services,
        "teams": sorted({owner for item in services for owner in item["owners"]}),
        "unowned": [item["service"] for item in services if not item["owners"]],
        "incomplete": sorted({*first, *second, *notes}),
        "graph_parse_errors": errors,
        "graph_indexed_at": indexed,
        "compiler_gaps": compiler_gaps,
        "unresolved_calls": unresolved,
    }


def code(value, limit=120):
    """Indexed text is untrusted. A code span stops mentions, links and HTML."""
    value = re.sub(r"[\s`|]+", " ", str(value)).strip()
    return "`" + (value[: limit - 1] + "…" if len(value) > limit else value or " ") + "`"


def markdown(report, rows=40, repository_url=None) -> str:
    services = report["services"]
    lines = [MARKER, "## Dependency impact", "", ci_report.path_summary(report), ""]
    if report.get("gate_checks"):
        lines.extend(["Selected gate checks · " + ", ".join(report["gate_checks"]), ""])
    if services:
        teams = f"{len(report['teams'])} known team{'s' * (len(report['teams']) != 1)}"
        lines.append(
            f"**{len(services)} other service{'s' * (len(services) != 1)}** and {teams} may depend on this change."
        )
    else:
        lines.append("No dependent services were found. This does not prove the change is safe.")
    if report.get("suggested_reviewers"):
        lines.append(
            "Suggested reviewers · " + ", ".join(code(o) for o in report["suggested_reviewers"][:20])
        )
    for move in report.get("route_moves", [])[:20]:
        lines.append(f"- Moved {code(move['route'])} from {code(move['before'])} to {code(move['after'])}")
    findings = [item for item in report["candidates"] if item["category"] != "added_dependency"]
    if findings:
        lines += ["", "### Contract changes", ""]
        for item in findings[:20]:
            label = item["category"].replace("_", " ")
            lines.append(
                f"- {label}: {code(item['target'])} at {code(item['path'] + ':' + str(item['line']))}"
                + (ci_publish.link(repository_url, item, report) if repository_url else "")
            )
        if len(findings) > 20:
            lines.append(f"- {len(findings) - 20} more in the JSON report")
    if services:
        lines += [
            "",
            "### Services to check",
            "",
            "| Service | Owner | Link | Evidence |",
            "| --- | --- | --- | --- |",
        ]
        for item in services[:rows]:
            owners = (
                ", ".join(code(o.removeprefix("team:"), 60) for o in item["owners"][:3]) or "No owner found"
            )
            fact = item["evidence"][0] if item["evidence"] else None
            cited = code(f"{fact['path']}:{fact['line']}") if fact else ""
            link = "direct" if item["hops"] <= 2 else f"{item['hops']} steps"
            lines.append(f"| {code(item['service'], 60)} | {owners} | {link} | {cited} |")
        if len(services) > rows:
            lines += ["", f"{len(services) - rows} more services are in the JSON report."]
    lines += [
        "",
        f"Shared graph · {code(report.get('graph_indexed_at') or 'time unavailable')} · working tree unchecked.",
    ]
    warnings = []
    if report.get("compiler_gaps"):
        warnings.append(f"Compiler coverage gaps in the visible graph: {report['compiler_gaps']}.")
    if report["incomplete"]:
        warnings.append("Incomplete impact analysis " + code(", ".join(report["incomplete"])))
    if report["changed_parse_errors"]:
        warnings.append(f"Changed files that could not be parsed: {len(report['changed_parse_errors'])}.")
    if report["graph_parse_errors"]:
        warnings.append(parse_warning(report["graph_parse_errors"]))
    if any(service.get("files_lower_bound") for service in services):
        warnings.append("Some per-service file totals are lower bounds. Check files_lower_bound in JSON.")
    if report["unresolved_calls"]:
        warnings.append(
            f"Calls in the shared graph whose target is unknown: {report['unresolved_calls']}. "
            "Any of them could depend on this change."
        )
    if report["unowned"]:
        warnings.append(f"Services with no recorded owner: {len(report['unowned'])}.")
    if warnings:
        lines += ["", "### Gaps", ""] + ["- " + warning for warning in warnings]
    lines += ["", "Links come from static analysis. Check the cited lines before acting."]
    return "\n".join(lines) + "\n"


def post(api, slug, number, body, token, call=request):
    """Update this tool's earlier comment instead of adding another."""
    if not re.fullmatch(r"[\w.-]+/[\w.-]+", slug) or number < 1:
        raise ValueError("Expected owner/repository and a pull request number")
    headers = {
        "Authorization": "Bearer " + token,
        "Accept": "application/vnd.github+json",
        "Content-Type": "application/json",
        "User-Agent": "depvoyage",
    }
    for page in range(1, 31):
        comments = call(
            api, "GET", f"/repos/{slug}/issues/{number}/comments?per_page=100&page={page}", None, headers
        )
        for comment in comments:
            # A person can paste the marker. Only replace a comment written by a bot.
            if comment["body"].startswith(MARKER) and comment["user"]["type"] == "Bot":
                call(api, "PATCH", f"/repos/{slug}/issues/comments/{comment['id']}", {"body": body}, headers)
                return "updated"
        if len(comments) < 100:
            break
    call(api, "POST", f"/repos/{slug}/issues/{number}/comments", {"body": body}, headers)
    return "created"


def run():
    parser = argparse.ArgumentParser(prog="depvoyage-pr", description=__doc__)
    parser.add_argument("base", type=Path, help="Git index of the target commit")
    parser.add_argument("head", type=Path, help="Git index of the proposed commit")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--graph", type=Path, help="Local shared graph or replica")
    source.add_argument("--hub-url", help="HTTPS MCP endpoint of the shared gateway")
    parser.add_argument("--output", type=Path, help="Write Markdown here instead of standard output")
    parser.add_argument("--json", type=Path, help="Write the full report")
    parser.add_argument(
        "--cucumber-repo",
        type=Path,
        help="Add local Java step hints for changed Git features to --json. Requires --git --code indexes.",
    )
    parser.add_argument(
        "--gate",
        action="store_true",
        help="Exit 2 when results are incomplete or lack an owner",
    )
    parser.add_argument(
        "--gate-on",
        choices=ci_report.OPTIONS,
        action="append",
        help="With --gate, replace the default checks. Repeat to include more checks.",
    )
    parser.add_argument(
        "--post",
        metavar="OWNER/REPO#NUMBER",
        help="Create or update one GitHub comment",
    )
    parser.add_argument(
        "--job-summary", action="store_true", help="Append counts only to GITHUB_STEP_SUMMARY"
    )
    parser.add_argument("--junit", type=Path, help="Write count-only JUnit XML for the selected gate checks")
    parser.add_argument(
        "--summary-only",
        action="store_true",
        help="Print counts only to stdout while retaining explicit output files",
    )
    parser.add_argument(
        "--github-check", metavar="OWNER/REPO", help="Publish a count-only check on the pinned head"
    )
    parser.add_argument("--gitlab-mr", metavar="PROJECT!IID", help="Update a count-only GitLab note")
    parser.add_argument("--repository-url", help="Link private Markdown findings to this GitHub repository")
    args = parser.parse_args()
    if args.gate_on and not args.gate:
        parser.error("--gate-on requires --gate")
    if args.cucumber_repo and not args.json:
        parser.error("--cucumber-repo requires --json for private step hints")
    if args.summary_only and args.post:
        parser.error("--summary-only cannot post a detailed comment.")
    summary_path = os.environ.get("GITHUB_STEP_SUMMARY") if args.job_summary else None
    if args.job_summary and not summary_path:
        parser.error("Set GITHUB_STEP_SUMMARY before using --job-summary")
    outputs = [
        p.resolve()
        for p in (args.output, args.json, args.junit, Path(summary_path) if summary_path else None)
        if p
    ]
    inputs = {p.resolve() for p in (args.base, args.head, args.graph) if p}

    inputs.update(Path(str(p) + suffix) for p in tuple(inputs) for suffix in ("-wal", "-shm", "-journal"))

    def identity(path):
        if path.exists():
            current = path.stat()
            return current.st_dev, current.st_ino
        return path

    if len(outputs) != len(set(map(identity, outputs))) or set(map(identity, inputs)).intersection(
        map(identity, outputs)
    ):
        parser.error("Choose separate output files outside the input databases.")
    target = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", args.post) if args.post else None
    if args.post and (not target or not os.environ.get("GITHUB_TOKEN")):
        parser.error("Use --post owner/repository#number and set GITHUB_TOKEN")
    if args.hub_url and not os.environ.get("DEPVOYAGE_TOKEN"):
        parser.error("Set DEPVOYAGE_TOKEN for the shared gateway")
    with closing(reader(args.base)) as base, closing(reader(args.head)) as head:
        if args.graph:
            with closing(reader(args.graph)) as shared:
                shared.execute("BEGIN")
                report = build(base, head, shared)
        else:
            report = build(base, head, remote(args.hub_url, os.environ["DEPVOYAGE_TOKEN"]))
        if args.cucumber_repo:
            from depvoyage import cucumber

            report["cucumber"] = cucumber.compare(args.cucumber_repo, base, head, report)
    if args.gate_on:
        report["gate_checks"] = list(dict.fromkeys(args.gate_on))
    body = markdown(report, repository_url=args.repository_url)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if args.output:
        args.output.write_text(body)
    if args.junit:
        args.junit.write_text(ci_report.junit(report), encoding="utf-8")
    if summary_path:
        with Path(summary_path).open("a", encoding="utf-8") as stream:
            stream.write("\n" + ci_report.summary(report))
    if args.summary_only or args.job_summary or args.junit:
        print(ci_report.summary(report), end="")
    elif not args.output:
        print(body)
    if args.github_check:
        ci_publish.check(
            request,
            os.environ.get("GITHUB_API_URL", "https://api.github.com"),
            args.github_check,
            os.environ.get("GITHUB_TOKEN", ""),
            report,
            args.gate,
        )
    if args.gitlab_mr:
        ci_publish.merge_note(
            request,
            os.environ.get("CI_API_V4_URL", "https://gitlab.com/api/v4"),
            args.gitlab_mr,
            os.environ.get("GITLAB_TOKEN", ""),
            report,
        )
    if target:
        api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        print(
            post(api, target[1], int(target[2]), body, os.environ["GITHUB_TOKEN"]),
            file=sys.stderr,
        )
    return 2 if args.gate and ci_report.held(report) else 0


def main():
    try:
        return run()
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        sqlite3.Error,
        http.client.HTTPException,
    ) as exc:
        # Keep credentials and private paths out of public build logs.
        print(f"Impact report unavailable ({type(exc).__name__}).", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
