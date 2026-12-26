"""Private, bounded evidence for the last managed change to a route or publisher."""

import hashlib
import json
import secrets

from depvoyage.services import Catalog


def generation():
    return secrets.token_hex(16)


def visible_generation(db, token):
    if not token:
        return None
    if restricted(db):
        prefixes = list(db.execute("SELECT prefix FROM permitted ORDER BY prefix"))
        return hashlib.sha256(json.dumps([token, prefixes]).encode()).hexdigest()
    return token


def restricted(db):
    return db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone() is not None


def active(groups):
    return {(group["id"], group["active"]) for group in groups.values()}


def contract_nodes(db, path, src, rel, target, line):
    nodes = {target}
    if rel == "handles":
        nodes.update(
            key
            for (key,) in db.execute(
                """SELECT src FROM edges WHERE path=? AND dst=? AND line=?
               AND rel IN ('http_handler','spring_handler','go_http_handler')""",
                (path, src, line),
            )
        )
    return nodes


def callers(db, catalog, path, src, rel, target, line):
    nodes = contract_nodes(db, path, src, rel, target, line)
    rows = []
    for node in sorted(nodes):
        for p, n, digest in db.execute(
            """SELECT DISTINCT path,line,digest FROM edges JOIN files USING(path)
               WHERE dst=? AND rel IN ('consumes','http_client','feign_calls','webclient_calls','ts_http')
               ORDER BY path,line LIMIT 21""",
            (node,),
        ):
            if len(rows) >= 20:
                return rows, True
            rows.append(
                dict(path=p, line=n, digest=digest, service=catalog.service(p), owners=catalog.owners(p)[0])
            )
    return rows, False


def capture(db, stage, metadata, selection, version):
    """Capture before clearing any files. Never carry evidence across workspace selections."""
    from depvoyage import review_service

    if stage is None:
        review_service.capture(db, stage, metadata, True)
        db.execute("DROP TABLE IF EXISTS previous_contracts")
        return []
    db.execute("CREATE TABLE IF NOT EXISTS previous_contracts(path TEXT PRIMARY KEY, body TEXT)")
    if (
        stage.job.reset
        or metadata.get("extractors") != version
        or json.loads(metadata.get("folder_selection", "null")) != selection
        or active(json.loads(metadata.get("worktrees", "{}"))) != active(stage.trees)
    ):
        review_service.capture(db, stage, metadata, True)
        db.execute("DELETE FROM previous_contracts")
        return []
    routes = review_service.capture(db, stage, metadata, False) or {}
    if not stage.changed and not stage.old:
        return []
    db.executemany("DELETE FROM previous_contracts WHERE path=?", ((p,) for p in stage.touched))
    catalog = Catalog(db)
    saved = []
    for path in sorted(stage.touched):
        stage.job.check()
        for src, rel, target, line, digest in db.execute(
            """SELECT src,rel,dst,line,digest FROM edges JOIN files USING(path)
               WHERE path=? AND rel IN ('publishes','handles') AND error IS NULL ORDER BY line,src,dst""",
            (path,),
        ):
            if len(saved) == 500:
                return saved
            sites, clipped = callers(db, catalog, path, src, rel, target, line)
            saved.append(
                dict(
                    path=path,
                    relation=rel,
                    target=target,
                    line=line,
                    digest=digest,
                    indexed_at=metadata.get("refreshed_at"),
                    generation=metadata.get("generation"),
                    quality="Stale",
                    callers=sites,
                    truncated=clipped,
                    route_key=routes.get((path, target, line)) if rel == "handles" else None,
                )
            )
    return saved


def save(db, saved):
    """A new method name alone is not a removed contract. Parse errors cannot prove deletion."""
    if not saved:
        return
    removed = {}
    after = None
    for row in saved:
        path = row["path"]
        key = row.pop("route_key", None)
        if db.execute("SELECT 1 FROM files WHERE path=? AND error IS NOT NULL", (path,)).fetchone():
            continue
        if not db.execute(
            "SELECT 1 FROM edges WHERE path=? AND rel=? AND dst=?", (path, row["relation"], row["target"])
        ).fetchone():
            if key:
                if after is None:
                    from depvoyage import review

                    after = review.route_sites(db)
                if len(after.get(key, ())) == 1:
                    continue
            removed.setdefault(path, []).append(row)
    db.executemany(
        "INSERT OR REPLACE INTO previous_contracts VALUES(?,?)",
        ((p, json.dumps(items)) for p, items in removed.items()),
    )
    db.execute(
        "DELETE FROM previous_contracts WHERE rowid NOT IN (SELECT rowid FROM previous_contracts ORDER BY rowid DESC LIMIT 500)"
    )


def read(db, paths):
    if (
        restricted(db)
        or not db.execute("SELECT 1 FROM sqlite_master WHERE name='previous_contracts'").fetchone()
    ):
        return []
    results = []
    for path in sorted(set(paths)):
        record = db.execute("SELECT body FROM previous_contracts WHERE path=?", (path,)).fetchone()
        if record:
            results.extend(json.loads(record[0]))
        if len(results) > 20:
            break
    return results
