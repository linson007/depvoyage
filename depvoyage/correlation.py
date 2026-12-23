"""Join visible exact locations to indexed history. Never read a checkout at query time."""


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
        if not row.get("error") or row["trace"] in seen or row.get("url") != site.get("url"):
            continue
        if (row.get("failure") or http_reason(row.get("http_status"))) != reason:
            continue
        prior.append(dict(path=path, line=line, digest=digest, trace=row["trace"], at=row["at"]))
        seen.add(row["trace"])
        if len(prior) == 3:
            break
    return prior
