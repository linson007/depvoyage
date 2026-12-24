"""Select a private, revision-pinned snapshot before a query or stdio session."""

import json
import re
from contextlib import closing

from depvoyage.json_util import read_artifact, unique
from depvoyage.publish_index import reader


def verify(db, pins):
    if (
        not isinstance(pins, dict)
        or not pins
        or any(
            not isinstance(v, str) or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", v)
            for v in pins.values()
        )
        or dict(db.execute("SELECT prefix,head FROM main.revisions")) != pins
    ):
        raise ValueError("View pins must match every indexed checkout")


def select(catalog, name, service, trace, environment, allow):
    from depvoyage import engine, graph

    entries = json.loads(read_artifact(catalog), object_pairs_hook=unique)
    if not isinstance(entries, dict) or any(
        not isinstance(entry, dict)
        or not isinstance(entry.get("pins"), dict)
        or not entry["pins"]
        or not isinstance(entry.get("db"), str)
        for entry in entries.values()
    ):
        raise ValueError("Each named view must specify a database and nonempty pins")
    if name:
        if name not in entries:
            raise ValueError("Unknown view")
        entry = entries[name]
        return catalog.parent / entry["db"], entry["pins"], None
    matches = []
    versions = set()
    for entry in entries.values():
        if environment != entry.get("environment") or service not in entry.get("services", {}):
            continue
        prefix = entry["services"][service]
        path = catalog.parent / entry["db"]
        with closing(reader(path)) as db:
            if allow and prefix and prefix not in {p + "/" for p in allow}:
                continue
            graph.restrict(db, allow)
            db.execute("BEGIN")
            engine.require_current_index(db)
            verify(db, entry["pins"])
            version = trace_version(db, service, trace, environment)
            if version:
                versions.add(version)
                if entry["pins"][prefix] == version:
                    matches.append((path, entry["pins"], version))
    if len(matches) != 1 or len(versions) != 1:
        raise ValueError("Expected one deployed view matching the visible service and trace revision")
    return matches[0]


def trace_version(db, service, trace, environment):
    rows = db.execute(
        """SELECT body FROM incidents WHERE service=? AND trace=? AND environment=? LIMIT 1001""",
        (service, trace, environment),
    ).fetchall()
    spans = [r for (body,) in rows if (r := json.loads(body))["kind"] == "span"]
    versions = {span.get("revision") for span in spans}
    if len(rows) > 1000 or len(versions) > 1 or None in versions:
        raise ValueError("Incomplete or mixed service versions in trace")
    return next(iter(versions), None)
