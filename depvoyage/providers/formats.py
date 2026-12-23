"""Translate explicit export formats into typed, source-bound candidate links."""

import re
from dataclasses import dataclass
from itertools import chain
from typing import Protocol
from urllib.parse import urlsplit


@dataclass(frozen=True)
class Relationship:
    source: str
    relation: str
    target: str
    path: str
    line: int
    peer: str
    confidence: str
    reference: str
    details: dict = None


class Provider(Protocol):
    name: str

    def relationships(self, document, index): ...


def text(value):
    return isinstance(value, str) and 0 < len(value) <= 512 and all(c.isprintable() for c in value)


class Graphify:
    name = "graphify"

    def relationships(self, document, index):
        nodes = document.get("nodes")
        links = document.get("links", document.get("edges"))
        if (
            not isinstance(nodes, list)
            or not isinstance(links, list)
            or document.get("graph", {}).get("schema_version", 1) != 1
        ):
            raise ValueError("Expected Graphify graph.json schema 1")
        symbols = {}
        communities = {}
        for item in nodes:
            key = item["id"]
            if not text(key) or key in symbols:
                raise ValueError("Invalid or duplicate Graphify node")
            path = item.get("source_file")
            label = item.get("label")
            if type(item.get("community")) is int:
                communities[key] = item["community"]
            symbols[key] = None
            if path not in index.files or not text(label):
                continue
            node = index.symbol(path, label.removesuffix("()").lstrip(".")) if item.get("_callable") else None
            symbols[key] = (path, node or "graphify:" + key)
        for pos, row in enumerate(links):
            a, b = symbols.get(row["source"]), symbols.get(row["target"])
            location = re.fullmatch(r"L([1-9]\d{0,8})(?:[-:]L?\d+)?", str(row.get("source_location")))
            relation = row.get("relation")
            if not a or not b or not location or row.get("source_file") != a[0] or not text(relation):
                yield None
                continue
            # Other graph associations remain navigable, but cannot imply execution.
            rel = "calls" if relation == "calls" else "graphify:" + relation
            yield Relationship(
                a[1],
                rel,
                b[1],
                a[0],
                int(location[1]),
                b[0],
                str(row.get("confidence", "unknown"))[:40],
                f"links/{pos}",
                {
                    side + "_community": communities[row[side]]
                    for side in ("source", "target")
                    if row[side] in communities
                },
            )


def contract_details(row):
    """Retain bounded field descriptions on their cited contract, never as executable links."""
    details = {"kind": row["contract_type"], "role": row["role"]}
    for key in ("service", "origin"):
        if text(row.get(key)):
            details[key] = row[key]
    schema = row.get("schema") or {}
    if schema:
        details["comparison_ready"] = schema.get("comparison_ready", True) is True
        for side in ("request_fields", "response_fields"):
            fields = schema.get(side, [])
            details[side] = [
                {"name": f["name"][:128], "type": f["type"][:128], "required": f.get("required") is True}
                for f in fields[:32]
                if text(f.get("name")) and text(f.get("type"))
            ]
            if len(details[side]) != len(fields) or any(f.get("children") or f.get("items") for f in fields):
                details["partial"] = True
    return details


class Repowise:
    name = "repowise"

    def relationships(self, document, index):
        if document.get("version") != 20 or not isinstance(document.get("contracts"), list):
            raise ValueError("Expected Repowise workspace contracts.json version 20")
        locations = {}
        for pos, row in enumerate(document["contracts"]):
            repo = row["repo"]
            path = repo + "/" + row["file_path"]
            line = row.get("line")
            kind = row["contract_type"]
            role = row["role"]
            if (
                path not in index.files
                or "/" in repo
                or type(line) != int
                or not 1 <= line <= 999999999
                or role not in ("consumer", "provider")
            ):
                yield None
                continue
            head = document.get("repo_provenance", {}).get(repo, {}).get("head")
            index.verify(path, head)
            symbol = row.get("symbol_id") or ""
            src = index.symbol(path, symbol.split("::")[-1]) if "::" in symbol else None
            src = src or "file:" + path
            cid = row["contract_id"]
            if not text(cid):
                yield None
                continue
            meta = row.get("meta") or {}
            role_provider = role == "provider"
            if kind == "topic" and cid.startswith("topic::"):
                dst = "topic:" + cid[7:]
                rel = "publishes" if role_provider else "consumes"
            elif kind == "http" and re.fullmatch(r"http::[A-Z]+::/[^?#]*", cid):
                _, verb, route = cid.split("::", 2)
                if role_provider:
                    dst = "route:" + verb + " " + route
                    rel = "handles"
                else:
                    # Do not infer a service identity from a relative path alone.
                    dst = "repowise:" + path + ":" + cid
                    rel = "calls_http"
                    host = meta.get("host")
                    matches = []
                    for caller, relation, target in index.at(path, line):
                        if (
                            caller != src
                            or not target.startswith("url:")
                            or not relation.startswith("calls_")
                        ):
                            continue
                        url = urlsplit(target[4:])
                        if host and url.hostname == host and url.path == route:
                            matches.append((relation, target))
                    if len(matches) == 1:
                        rel, dst = matches[0]
            else:
                # Keep unmatched contract IDs repository-local.
                dst = "repowise:" + repo + ":" + cid
                rel = "provides" if role_provider else "uses"
            locations.setdefault((path, role, cid), []).append((symbol, src, line))
            yield Relationship(
                src,
                rel,
                dst,
                path,
                line,
                path,
                str(row.get("confidence", "unknown"))[:40],
                f"contracts/{pos}",
                contract_details(row),
            )

        # Use only explicit workspace matches. Never join two different hosts by suffix.
        for group, pos, link in chain.from_iterable(
            ((key, i, item) for i, item in enumerate(document.get(key, [])))
            for key in ("contract_links", "service_links")
        ):

            def resolve(role, link=link):
                path = link[role + "_repo"] + "/" + link[role + "_file"]
                cid = (link.get("consumer_contract_id") if role == "consumer" else None) or link[
                    "contract_id"
                ]
                symbol = link.get(role + "_symbol_id")
                matches = [
                    (node, path, line)
                    for name, node, line in locations.get((path, role, cid), [])
                    if not symbol or name == symbol
                ]
                if len(matches) == 1:
                    return matches[0]

            client = resolve("consumer")
            server = resolve("provider")
            match = link.get("match_type")
            if not client or not server or match not in ("exact", "candidate", "manual"):
                yield None
                continue
            if link["contract_type"] == "topic":
                client, server = server, client
            yield Relationship(
                client[0],
                "contract_" + match,
                server[0],
                client[1],
                client[2],
                server[1],
                str(link.get("confidence", "unknown"))[:40],
                f"{group}/{pos}",
                {
                    k: link[k]
                    for k in ("strategy", "contract_type", "consumer_service", "provider_service")
                    if text(link.get(k))
                },
            )
