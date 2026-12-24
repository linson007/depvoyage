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

from depvoyage import graph, review
from depvoyage.impact import TESTS, path_nodes, traverse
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
    files = {"file:" + path for path in changed if not TESTS.search(path)}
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

    return run


def dependents(run, nodes, own):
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
    for start in range(0, len(nodes), BATCH):
        offset = 0
        while offset is not None:
            page = run(nodes=nodes[start : start + BATCH], offset=offset, limit=200)
            notes.update(page["search_incomplete"])
            if page.get("status") == "unknown_start":
                notes.add("unknown_start")
            errors = max(errors, page["parse_errors"]["in_scope"])
            unresolved = max(unresolved, page["unresolved_calls"]["total"])
            for group in page["groups"]:
                if group["root"] in own:
                    continue
                entry = services.setdefault(group["root"], dict(group, evidence=list(group["evidence"])))
                if entry is not group:
                    entry["hops"] = min(entry["hops"], group["hops"])
                    entry["files"] = max(entry["files"], group["files"])
                    entry["owners"] = sorted(set(entry["owners"]) | set(group["owners"]))
                    entry["relations"] = sorted(set(entry["relations"]) | set(group["relations"]))
            offset = page["next_offset"]
            if len(services) >= MAX_SERVICES:
                notes.add("service_limit")
                offset = None
    ordered = sorted(services.values(), key=lambda g: (g["hops"], g["service"], g["root"]))
    return ordered, sorted(notes), errors, unresolved


def build(base, head, run):
    """Compare two snapshots, then ask the shared graph who uses the touched contracts."""
    comparison = review.compare(base, head)
    changed = comparison["changed"]
    before, first = contracts(base, changed)
    after, second = contracts(head, changed)
    catalog = Catalog(head)
    own = {catalog.root(path) for path in changed}
    services, notes, errors, unresolved = (
        dependents(run, before | after, own) if before | after else ([], [], 0, 0)
    )
    return {
        "changed_files": len(changed),
        "contracts": sorted(n for n in before | after if not n.startswith("file:")),
        "candidates": comparison["candidates"],
        "changed_parse_errors": comparison["changed_parse_errors"],
        "services": services,
        "teams": sorted({owner for item in services for owner in item["owners"]}),
        "unowned": [item["service"] for item in services if not item["owners"]],
        "incomplete": sorted({*first, *second, *notes}),
        "graph_parse_errors": errors,
        "unresolved_calls": unresolved,
    }


def code(value, limit=120):
    """Indexed text is untrusted. A code span stops mentions, links and HTML."""
    value = re.sub(r"[\s`|]+", " ", str(value)).strip()
    return "`" + (value[: limit - 1] + "…" if len(value) > limit else value or " ") + "`"


def markdown(report, rows=40):
    services = report["services"]
    lines = [MARKER, "## Dependency impact", ""]
    if services:
        teams = f"{len(report['teams'])} known team{'s' * (len(report['teams']) != 1)}"
        lines.append(
            f"**{len(services)} other service{'s' * (len(services) != 1)}** and {teams} may depend on this change."
        )
    else:
        lines.append("No dependent services were found. This does not prove the change is safe.")
    findings = [item for item in report["candidates"] if item["category"] != "added_dependency"]
    if findings:
        lines += ["", "### Contract changes", ""]
        for item in findings[:20]:
            label = item["category"].replace("_", " ")
            lines.append(
                f"- {label}: {code(item['target'])} at {code(item['path'] + ':' + str(item['line']))}"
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
    warnings = []
    if report["incomplete"]:
        warnings.append("Incomplete impact analysis " + code(", ".join(report["incomplete"])))
    if report["changed_parse_errors"]:
        warnings.append(f"Changed files that could not be parsed: {len(report['changed_parse_errors'])}.")
    if report["graph_parse_errors"]:
        warnings.append(
            f"Files in reached services that could not be parsed: {report['graph_parse_errors']}."
        )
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


def main():
    parser = argparse.ArgumentParser(prog="depvoyage-pr", description=__doc__)
    parser.add_argument("base", type=Path, help="Git index of the target commit")
    parser.add_argument("head", type=Path, help="Git index of the proposed commit")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--graph", type=Path, help="Local shared graph or replica")
    source.add_argument("--hub-url", help="HTTPS MCP endpoint of the shared gateway")
    parser.add_argument("--output", type=Path, help="Write Markdown here instead of standard output")
    parser.add_argument("--json", type=Path, help="Write the full report")
    parser.add_argument(
        "--gate", action="store_true", help="Exit 2 when results are incomplete or lack an owner"
    )
    parser.add_argument("--post", metavar="OWNER/REPO#NUMBER", help="Create or update one GitHub comment")
    args = parser.parse_args()
    target = re.fullmatch(r"([\w.-]+/[\w.-]+)#(\d+)", args.post) if args.post else None
    if args.post and (not target or not os.environ.get("GITHUB_TOKEN")):
        parser.error("Use --post owner/repository#number and set GITHUB_TOKEN")
    if args.hub_url and not os.environ.get("DEPVOYAGE_TOKEN"):
        parser.error("Set DEPVOYAGE_TOKEN for the shared gateway")
    with closing(reader(args.base)) as base, closing(reader(args.head)) as head:
        if args.graph:
            with closing(reader(args.graph)) as shared:
                report = build(base, head, lambda **query: graph.run(shared, "impact_summary", **query))
        else:
            report = build(base, head, remote(args.hub_url, os.environ["DEPVOYAGE_TOKEN"]))
    body = markdown(report)
    if args.json:
        args.json.write_text(json.dumps(report, indent=2) + "\n")
    if args.output:
        args.output.write_text(body)
    else:
        print(body)
    if target:
        api = os.environ.get("GITHUB_API_URL", "https://api.github.com")
        print(post(api, target[1], int(target[2]), body, os.environ["GITHUB_TOKEN"]), file=sys.stderr)
    return (
        2
        if args.gate
        and (
            report["incomplete"]
            or report["changed_parse_errors"]
            or report["graph_parse_errors"]
            or report["unowned"]
        )
        else 0
    )


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, sqlite3.Error, http.client.HTTPException) as exc:
        # Keep credentials and private paths out of public build logs.
        print(f"Impact report unavailable ({type(exc).__name__}).", file=sys.stderr)
        sys.exit(2)
