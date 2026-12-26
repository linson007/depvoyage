"""Associate static interfaces with visible, explicitly named services at query time."""

import json
from collections import defaultdict

from depvoyage import test_selection
from depvoyage.services import Catalog


class Identities:
    """Keep caller identity separate from folder and host suggestions used for discovery."""

    def __init__(self, db):
        self.registry = defaultdict(dict)
        self.spring = defaultdict(dict)
        self.tests = test_selection.java_tests(db)
        for value, path, line, digest in db.execute(
            """SELECT symbol,path,line,digest FROM bindings JOIN files USING(path)
            WHERE role GLOB 'svc_*' AND role='svc_declared' ORDER BY path,line"""
        ):
            entry = json.loads(value)
            site = dict(path=path, line=line, digest=digest)
            self.registry[entry["path"]]["service:" + entry["name"]] = site
        for service, path, line, digest in db.execute(
            """SELECT dst,path,line,digest FROM edges JOIN files USING(path)
            WHERE rel='application_name' ORDER BY path,line"""
        ):
            module, sep, _ = path.rpartition("src/main/resources/")
            if sep and (not module or module.endswith("/")):
                self.spring[module + "src/main/java/"][service] = dict(path=path, line=line, digest=digest)
        self.names = {
            name for groups in (self.registry, self.spring) for names in groups.values() for name in names
        }

    def choices(self, path):
        from depvoyage.context import SUFFIXES

        if (
            not path.endswith(SUFFIXES + (".sql",))
            or test_selection.exclude_from_package(path, self.tests)
            or test_selection.is_support(path)
        ):
            return None
        for groups in (self.registry, self.spring):
            for folder in Catalog.ancestors(path):
                if folder in groups:
                    return groups[folder]
        return {}

    def owner(self, path):
        choices = self.choices(path)
        return next(iter(choices.items())) if choices and len(choices) == 1 else None

    def candidate(self, node, path):
        """Do not combine unassigned callers with an explicitly named service."""
        choices = self.choices(path)
        if choices is None:
            return False
        if choices:
            return len(choices) == 1 and node in choices
        return node not in self.names

    def prefixes(self, node):
        """Scan each selected path at most once. Check nested overrides per file."""
        candidates = {
            path
            for groups in (self.registry, self.spring)
            for path, choices in groups.items()
            if len(choices) == 1 and node in choices
        }
        for path in sorted(candidates):
            if not any(p != path and p in candidates for p in Catalog.ancestors(path)):
                yield path

    def clients(self, db, node, result):
        """Project client edges for reconciliation. Preserve original nodes in every citation."""
        from depvoyage import graph
        from depvoyage.context import visible_topic

        revisions = {}
        remaining = 500
        for prefix in self.prefixes(node):
            rows = db.execute(
                """SELECT src,rel,dst,path,line,digest FROM edges JOIN files USING(path)
                WHERE path>=? AND path<? AND (rel IN ('feign_calls','webclient_calls','publishes','consumes',
                'reads_table','writes_table') OR rel GLOB 'calls_*' OR (rel='http_client' AND EXISTS (
                    SELECT 1 FROM bindings b WHERE b.role='spring_url_lookup' AND b.path=edges.path
                    AND b.node=edges.dst AND b.line=edges.line)))
                AND (dst GLOB 'service-http:*' OR dst GLOB 'url:*' OR dst GLOB 'topic:*'
                OR (dst GLOB 'table:*' AND dst NOT GLOB 'table:~*')
                OR (rel IN ('publishes','consumes') AND dst GLOB 'config:*'))
                ORDER BY path,line,src,rel,dst LIMIT ?""",
                (prefix, prefix[:-1] + "0" if prefix else "\U0010ffff", remaining + 1),
            )
            for row in rows:
                if remaining == 0 or len(result["evidence"]) >= 100:
                    result["truncated"] = True
                    return
                remaining -= 1
                owner = self.owner(row[3])
                if not owner or owner[0] != node:
                    continue
                site = owner[1]
                fact = dict(
                    graph.fact(db, row, revisions),
                    provider="native",
                    service_config=site["path"],
                    service_site=site,
                )
                target = row[2]
                if target.startswith("config:"):
                    setting = visible_topic(db, target)
                    if not setting:
                        continue
                    target, sites = setting
                    fact.update(resolved_target=target, configuration=sites)
                src, dst = (target, node) if row[1] == "consumes" else (node, target)
                result["relationships"].append(
                    dict(source=src, target=dst, relation=row[1], citations=[len(result["evidence"])])
                )
                result["evidence"].append(fact)

    def endpoints(self, edge, ref):
        """Use the same identity from the topic or table end without rewriting provider evidence."""
        src, dst = edge["source"], edge["target"]
        if ref["provider"] == "native" and edge["relation"] in (
            "publishes",
            "consumes",
            "reads_table",
            "writes_table",
        ):
            if not dst.startswith("table:~") and (owner := self.owner(ref["path"])):
                name, site = owner
                ref.update(service_config=site["path"], service_site=site)
                return (src, name) if edge["relation"] == "consumes" else (name, dst)
        return src, dst
