"""Incremental provider projection. Every read joins both ends to scoped native files."""

import hashlib
import json
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path

from .formats import Graphify, Repowise

ADAPTERS = {p.name: p for p in (Graphify(), Repowise())}
SCHEMA = """
CREATE TABLE IF NOT EXISTS provider_links(
 key TEXT PRIMARY KEY,provider TEXT,src TEXT,rel TEXT,dst TEXT,path TEXT,line INTEGER,
 digest TEXT,peer TEXT,peer_digest TEXT,revision TEXT,peer_revision TEXT,
 confidence TEXT,ref TEXT,artifact TEXT,imported TEXT,verification TEXT);
CREATE TABLE IF NOT EXISTS provider_details(key TEXT PRIMARY KEY, details TEXT);
CREATE INDEX IF NOT EXISTS provider_src ON provider_links(src);
CREATE INDEX IF NOT EXISTS provider_dst ON provider_links(dst);
CREATE TABLE IF NOT EXISTS provider_terms(term TEXT,node TEXT,key TEXT,PRIMARY KEY(term,node,key));
CREATE INDEX IF NOT EXISTS terms_key ON provider_terms(key);
"""
# Avoid exposing even the name of a denied target through a visible caller.
VISIBLE = """ FROM provider_links p JOIN files a ON a.path=p.path JOIN files b ON b.path=p.peer
LEFT JOIN revisions r ON r.prefix=substr(p.path,1,instr(p.path,'/'))
LEFT JOIN revisions s ON s.prefix=substr(p.peer,1,instr(p.peer,'/')) """
CURRENT = """ (a.digest=p.digest AND b.digest=p.peer_digest
 AND coalesce(r.head,(SELECT head FROM revisions WHERE prefix=''),'')=p.revision
 AND coalesce(s.head,(SELECT head FROM revisions WHERE prefix=''),'')=p.peer_revision) """


class Index:
    def __init__(self, db, attest):
        self.db = db
        self.files = dict(db.execute("SELECT path,digest FROM files"))
        self.heads = dict(db.execute("SELECT prefix,head FROM revisions"))
        self.attest = attest
        self.symbols = lru_cache(maxsize=2048)(self._symbols)
        self.unverified = set()

    def head(self, path):
        return self.heads.get(path.partition("/")[0] + "/", self.heads.get("", ""))

    def verify(self, path, head):
        if head and self.head(path):
            if head != self.head(path):
                raise ValueError("Provider revision differs from indexed checkout")
        elif not self.attest:
            raise ValueError(
                "Missing comparable revision. Verify identical inputs before using --attest-snapshot"
            )
        else:
            self.unverified.add(path)

    def _symbols(self, path):
        nodes = set()
        for a, b in self.db.execute("SELECT src,dst FROM edges WHERE path=?", (path,)):
            for node in (a, b):
                if node.startswith(
                    tuple(lang + ":" + path + "." for lang in ("python", "typescript", "go", "java"))
                ):
                    nodes.add(node)
        return nodes

    def symbol(self, path, name):
        matches = [n for n in self.symbols(path) if n.endswith("." + name)]
        if len(matches) == 1:
            return matches[0]

    def at(self, path, line):
        return self.db.execute("SELECT src,rel,dst FROM edges WHERE path=? AND line=?", (path, line))


def invalidate(db):
    from depvoyage.change_evidence import generation

    db.execute("INSERT OR REPLACE INTO metadata VALUES('generation',?)", (generation(),))


def remove_export(db, provider, artifact):
    """Remove just the generation displayed when the operator confirmed."""
    with db:
        db.execute("BEGIN IMMEDIATE")
        keys = list(
            db.execute("SELECT key FROM provider_links WHERE provider=? AND artifact=?", (provider, artifact))
        )
        if not keys:
            raise ValueError("Export changed or unavailable. Reload Integrations.")
        for table in ("provider_terms", "provider_details", "provider_links"):
            db.executemany(f"DELETE FROM {table} WHERE key=?", keys)
        invalidate(db)
    return {"removed": len(keys)}


def ingest(db, provider, artifact, *, attest=False, preview=False, expected=None, generation=None):
    """Replace one export atomically. A failed import preserves the previous generation."""
    from depvoyage.context import endpoint_key
    from depvoyage.graph import terms

    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='files'").fetchone():
        raise ValueError("Index native sources first")
    if db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone():
        raise ValueError("Import requires an operator connection")
    with Path(artifact).open("rb") as stream:
        data = stream.read(128 * 1024 * 1024 + 1)
    if len(data) > 128 * 1024 * 1024:
        raise ValueError("Export exceeds 128 MiB")
    digest = hashlib.sha256(data).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError("Export changed since preview. Review the new export first.")
    doc = json.loads(data)
    if not isinstance(doc, dict):
        raise ValueError("Expected a JSON object")  # noqa: TRY004 - malformed external input
    adapter = ADAPTERS[provider]
    stamp = datetime.now(timezone.utc).isoformat()
    with db:
        db.executescript("BEGIN IMMEDIATE;\n" + SCHEMA)
        index = Index(db, attest)
        previous = {
            key: old
            for key, old in db.execute(
                "SELECT key,artifact FROM provider_links WHERE provider=?", (provider,)
            )
        }
        if preview or generation is not None:
            refreshed = db.execute("SELECT value FROM metadata WHERE key='refreshed_at'").fetchone()
            current = hashlib.sha256(json.dumps([refreshed, previous], sort_keys=True).encode()).hexdigest()
            if generation is not None and current != generation:
                raise ValueError("Index or provider changed since preview. Review the export again.")
        if digest in previous.values():
            active = db.execute(
                "SELECT count(*)" + VISIBLE + " WHERE " + CURRENT + " AND provider=?", (provider,)
            ).fetchone()[0]
            # Missing files are excluded by the joins. Never rebind an old export after source edits.
            if active != len(previous):
                raise ValueError("Unchanged export refers to stale files. Regenerate the provider export.")
        seen = set()
        skipped = changed = duplicates = 0
        try:
            for row in adapter.relationships(doc, index):
                if row is None:
                    skipped += 1
                    continue
                if provider == "graphify":
                    # A global graph's single HEAD cannot attest each child checkout.
                    head = doc.get("built_at_commit") if "" in index.heads else None
                    index.verify(row.path, head)
                    index.verify(row.peer, head)
                verification = (
                    "attested" if index.unverified.intersection((row.path, row.peer)) else "revision"
                )
                fields = (
                    provider,
                    row.source,
                    row.relation,
                    row.target,
                    row.path,
                    row.line,
                    index.files[row.path],
                    row.peer,
                    index.files[row.peer],
                    index.head(row.path),
                    index.head(row.peer),
                    row.confidence,
                )
                key = hashlib.sha256(json.dumps(fields).encode()).hexdigest()
                if key in seen:
                    duplicates += 1
                    continue
                seen.add(key)
                db.execute(
                    "INSERT OR REPLACE INTO provider_details VALUES(?,?)",
                    (key, json.dumps(row.details or {})),
                )
                if route := endpoint_key(row.target, row.relation):
                    db.execute("INSERT OR IGNORE INTO provider_terms VALUES(?,?,?)", (route, row.target, key))
                if previous.get(key) == digest:
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO provider_links VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (key, *fields, row.reference, digest, stamp, verification),
                )
                if key not in previous:
                    db.executemany(
                        "INSERT OR IGNORE INTO provider_terms VALUES(?,?,?)",
                        ((term, node, key) for node in (row.source, row.target) for term in terms(node)),
                    )
                    changed += 1
        except (KeyError, TypeError, AttributeError, OverflowError) as exc:
            raise ValueError("Invalid provider record") from exc
        removed = previous.keys() - seen
        for table in ("provider_terms", "provider_details", "provider_links"):
            db.executemany(f"DELETE FROM {table} WHERE key=?", ((key,) for key in removed))
        if preview:
            db.rollback()
        else:
            invalidate(db)
    return {
        **({"artifact": digest, "generation": current} if preview else {}),
        "provider": provider,
        "links": len(seen),
        "added": changed,
        "removed": len(removed),
        "duplicates": duplicates,
        "skipped": skipped,
    }


def installed(db):
    return db.execute("SELECT 1 FROM sqlite_master WHERE name='provider_links'").fetchone() is not None


def health(db):
    if not installed(db):
        return {}
    result = {}
    for name, total, current, attested in db.execute(
        "SELECT provider,count(*),sum("
        + CURRENT
        + "),sum(verification='attested')"
        + VISIBLE
        + " GROUP BY provider"
    ):
        result[name] = {"active": current, "stale": total - current, "attested": attested}
    return result


def search(db, tokens, providers):
    if not installed(db) or not tokens or not providers:
        return []
    marks = ",".join("?" for _ in tokens)
    names = ",".join("?" for _ in providers)
    return [
        node
        for (node,) in db.execute(
            "SELECT t.node"
            + VISIBLE
            + " JOIN provider_terms t ON t.key=p.key WHERE "
            + CURRENT
            + f" AND t.term IN ({marks}) AND provider IN ({names}) GROUP BY t.node ORDER BY count(DISTINCT term) DESC,t.node LIMIT 6",
            (*tokens, *providers),
        )
    ]


def links(db, where, args):
    if not installed(db):
        return
    sql = (
        """SELECT p.key,provider,p.src,p.rel,p.dst,p.path,p.line,p.digest,p.peer,p.peer_digest,
        p.revision,p.peer_revision,p.confidence,p.ref,p.artifact,p.imported,p.verification"""
        + VISIBLE
        + " WHERE "
        + CURRENT
        + " AND ("
        + where
        + ") ORDER BY provider,p.path,p.line,p.key LIMIT 101"
    )
    for row in db.execute(sql, args):
        yield dict(
            zip(
                [
                    "key",
                    "provider",
                    "source",
                    "relation",
                    "target",
                    "path",
                    "line",
                    "digest",
                    "peer",
                    "peer_digest",
                    "revision",
                    "peer_revision",
                    "confidence",
                    "reference",
                    "artifact_sha256",
                    "imported",
                    "verification",
                ],
                row,
            )
        )


def neighbors(db, node, providers):
    if providers:
        marks = ",".join("?" for _ in providers)
        yield from links(db, f"(p.src=? OR p.dst=?) AND provider IN ({marks})", (node, node, *providers))


def evidence(db, key):
    result = next(links(db, "p.key=?", (key,)), None)
    if result is None:
        raise ValueError("Provider evidence unavailable or changed")
    if db.execute("SELECT 1 FROM sqlite_master WHERE name='provider_details'").fetchone():
        row = db.execute("SELECT details FROM provider_details WHERE key=?", (key,)).fetchone()
        if row:
            result["details"] = json.loads(row[0])
    return result
