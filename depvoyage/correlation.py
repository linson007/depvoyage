"""Join visible exact locations to indexed history. Never read a checkout at query time."""

import re
from urllib.parse import urlsplit


def http_key(event):
    return event.get("url"), event.get("method", ""), event.get("service", "")


def http_link(db, url, method, service, identities):
    """Prefer literal URLs. A known verb permits a unique same-host template."""
    from depvoyage import graph

    result = {"url": url, "service": service, "status": "runtime_only", "callers": []}
    node = "service:" + service
    if method:
        result["method"] = method
    address = urlsplit(url)
    where = "rel=?" if method else "rel GLOB 'calls_*'"
    verb = ("calls_" + method.lower(),) if method else ()
    select = """SELECT src,rel,dst,path,line,digest FROM edges JOIN files USING(path) WHERE """
    order = " ORDER BY path,line,src,rel,dst LIMIT 101"
    rows = []
    typed = "service-http:" + method + " " + address.netloc
    spring = """(rel IN ('feign_calls','webclient_calls') OR (rel='http_client' AND EXISTS (
        SELECT 1 FROM bindings b WHERE b.role='spring_url_lookup' AND b.path=edges.path
        AND b.node=edges.dst AND b.line=edges.line)))"""
    literals = [("url:" + url, where, verb)]
    if method:
        literals.append((typed + (address.path or "/"), spring, ()))
    for target, clause, params in literals:
        for index, row in enumerate(db.execute(select + "dst=? AND " + clause + order, (target, *params))):
            if index == 100:
                result["status"] = "incomplete"
                return result, True
            if identities.candidate(node, row[3]):
                rows.append(row)
    limited = len(rows) > 10
    if rows:
        result["status"] = "endpoint_match"
    elif method and "{" not in url:
        wanted = (address.path or "/").split("/")
        patterns = set()
        for base, match, params in (
            ("url:" + address.scheme + "://" + address.netloc, where, verb),
            (typed, spring, ()),
        ):
            query = select + "dst>=? AND dst<? AND instr(dst,'{')>0 AND " + match + " LIMIT 101"
            for index, row in enumerate(db.execute(query, (base + "/", base + "0", *params))):
                if index == 100:
                    result["status"] = "incomplete"
                    return result, True
                if not identities.candidate(node, row[3]):
                    continue
                pattern = re.sub(r"\{[\w.-]*\}", "{}", row[2][len(base) :])
                parts = pattern.split("/")
                if len(parts) == len(wanted) and all(
                    p == value or (p == "{}" and value) for p, value in zip(parts, wanted)
                ):
                    patterns.add(pattern)
                    rows.append(row)
        if len(patterns) > 1:
            result["status"] = "ambiguous_template"
            return result, False
        if rows:
            result.update(status="template_match", template=patterns.pop())
            limited = len(rows) > 10
    revisions = {}
    if rows:
        result["caller_identity"] = "visible_mapping" if node in identities.names else "unverified"
    for row in sorted(rows, key=lambda r: (r[3], r[4], r[0], r[1]))[:10]:
        fact = graph.fact(db, row, revisions)
        if owner := identities.owner(row[3]):
            fact["service_site"] = owner[1]
        result["callers"].append(
            {
                key: fact[key]
                for key in (
                    "path",
                    "line",
                    "digest",
                    "source",
                    "relation",
                    "configuration",
                    "service_site",
                    "conditional",
                    "argument_line",
                    "default_line",
                )
                if key in fact
            }
        )
    return result, limited


def location(db, path, line, digest, deployed):
    prefix = path.partition("/")[0] + "/"
    row = db.execute("SELECT head FROM revisions WHERE prefix IN (?, '') LIMIT 1", (prefix,)).fetchone()
    head = row[0] if row else None
    state = "unknown" if not (head and deployed) else "match" if deployed == head else "mismatch"
    result = dict(path=path, line=line, digest=digest, indexed_revision=head, deployment=state)
    if head and state != "mismatch":
        change = db.execute(
            """SELECT parent FROM changes_at_head WHERE path=? AND start<=? AND end>=?
                             LIMIT 1""",
            (path, line, line),
        ).fetchone()
        if change:
            result["changed_from"] = change[0]
    return result


def correlate(db, site, callers):
    deployed = site.get("revision")
    matches = []
    frame = site.get("frame")
    if frame:
        path, line = frame["file"], frame["line"]
        row = db.execute(
            """SELECT digest FROM files JOIN excerpts USING(path)
                           WHERE path=? AND line=?""",
            (path, line),
        ).fetchone()
        if not row:
            from depvoyage import context

            if context.active(db):
                visible = db.execute("SELECT digest FROM files WHERE path=?", (path,)).fetchone()
                if visible:
                    try:
                        context.file_at(db, path, visible[0], line=line, count=1)
                        row = visible
                    except ValueError:
                        pass
        if row:
            matches.append(dict(kind="frame", **location(db, path, line, row[0], deployed)))
    for caller in callers:
        path, line = caller["path"], caller["line"]
        link = location(db, path, line, caller["digest"], deployed)
        matches.append(dict(kind="http_call", **link))
        if link["deployment"] == "mismatch":
            continue
        settings = db.execute(
            """SELECT use.src,definition.path,definition.line,definition.dst,files.digest
             FROM edges AS use JOIN edges AS definition ON definition.src=use.src
             JOIN files ON files.path=definition.path
             WHERE use.path=? AND use.line=? AND use.dst=? AND use.rel='timeout_for'
             AND definition.rel='timeout_value' ORDER BY definition.path,definition.line LIMIT 5""",
            (path, line, "url:" + site["url"]),
        )
        for key, source, n, value, digest in settings:
            matches.append(
                dict(
                    kind="timeout_setting", key=key, value=value, **location(db, source, n, digest, deployed)
                )
            )
    return matches


def history(db, site):
    """Same service, environment and failure signature, prior to this span. Context only."""
    import json

    from depvoyage.root_cause import http_reason

    reason = site.get("failure") or http_reason(site.get("http_status"))
    if not reason:
        return []
    prior = []
    seen = set()
    rows = db.execute(
        """SELECT path,line,digest,body FROM incidents JOIN files USING(path)
          WHERE environment=? AND service=? AND at<? AND trace IS NOT NULL AND trace!=?
          ORDER BY at DESC, path,line LIMIT 100""",
        (site["environment"], site["service"], site["at"], site["trace"]),
    )
    for path, line, digest, body in rows:
        row = json.loads(body)
        if not row.get("error") or row["trace"] in seen or http_key(row) != http_key(site):
            continue
        if (row.get("failure") or http_reason(row.get("http_status"))) != reason:
            continue
        prior.append(dict(path=path, line=line, digest=digest, trace=row["trace"], at=row["at"]))
        seen.add(row["trace"])
        if len(prior) == 3:
            break
    return prior
