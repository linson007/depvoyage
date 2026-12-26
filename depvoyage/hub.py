"""Publish signed per-repository facts and merge them into one shared service graph.

Continuous integration indexes one repository and exports contract-level facts, without
source text by default. A store keeps the last good bundle of every repository. Each
query host builds a local SQLite graph and applies only the bundles that changed.
"""

import argparse
import asyncio
import base64
import gzip
import hashlib
import hmac
import http.client
import io
import json
import os
import re
import sqlite3
import subprocess
import sys
import time
from contextlib import closing
from datetime import datetime, timezone
from fnmatch import fnmatchcase
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from depvoyage import change_evidence, context, engine, java_context, services
from depvoyage.gateway import check_file
from depvoyage.impact import SOURCE_DEPENDS, TARGET_DEPENDS, adjacent
from depvoyage.json_util import unique
from depvoyage.relations import OBSERVATIONS

FORMAT = "depvoyage-facts-v1"
DEPLOYMENT = "depvoyage-deployment-v1"
KEEP_REVISIONS = 20
ENVIRONMENT = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")
MAX_BUNDLE = 64 * 1024 * 1024
MAX_PAYLOAD = 512 * 1024 * 1024
MAX_HOOK = 5 * 1024 * 1024
REPOSITORY = re.compile(r"[A-Za-z0-9_][\w.-]{0,99}")
REVISION = re.compile(r"[a-f0-9]{40}(?:[a-f0-9]{24})?")
# Links recomputed after a merge. Exporting them would preserve a stale peer.
DERIVED = {
    "http_client",
    "http_handler",
    "spring_handler",
    "go_http_handler",
    "grpc_calls",
    "grpc_go_handler",
    "selects_workload",
}
CODE = {
    "calls",
    "py_calls",
    "py_receiver",
    "imports_symbol",
    "ts_calls",
    "java_calls",
    "go_calls",
    "java_overrides",
}
# Rebuilt from published SCIP occurrences on the query host.
SYMBOLS = {"uses_symbol", "defined_in"}
RELATIONS = (
    SOURCE_DEPENDS
    | TARGET_DEPENDS
    | {
        "application_name",
        "context_path",
        "cloud_context",
        "cloud_profile_context",
        "requests_version",
        "provides_version",
        "owned_by",
        "blocks",
        "supports",
        "constraint",
        "requires",
        "alias",
        "declares_type",
        "requires_field",
        "service_dns",
        "configured_address",
        "declares_avro",
    }
    | {"calls_" + verb for verb in ("get", "post", "put", "delete", "patch", "http")}
) - (DERIVED | CODE | SYMBOLS)
ROLES = re.compile(r"(?:svc|rpc|kit|deploy)_\w+|http_route|java_choice|java_forwarded|java_default")


def text(value, limit=2048, empty=False):
    return isinstance(value, str) and (empty or bool(value)) and len(value) <= limit


def commit_info(root, repository, revision):
    """Read real parent IDs even in shallow CI checkouts."""
    output = subprocess.check_output(
        ["git", "-C", str(root / repository), "cat-file", "commit", revision], timeout=30
    )
    headers = output.partition(b"\n\n")[0].splitlines()
    committer = next(line for line in headers if line.startswith(b"committer "))
    parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
    return {"committed_at": int(committer.split()[-2]), "parents": parents}


def internal_calls(db, scope):
    """Summarize which published routes and topics rely on which outgoing calls.

    Without this, a shared graph would stop at the first service, because the calls
    between functions inside a repository are not published.
    """
    providers = {}
    for path, src, rel, dst, line in db.execute(
        """SELECT path,src,rel,dst,line FROM edges WHERE path>=? AND path<? AND rel IN
           ('handles','publishes','http_handler','spring_handler','go_http_handler','grpc_handler','grpc_go_handler')
           ORDER BY path,line""",
        scope,
    ):
        providers.setdefault(src if rel in ("handles", "publishes") else dst, (path, line))
    clients = {
        src
        for (src,) in db.execute(
            """SELECT DISTINCT src FROM edges WHERE path>=? AND path<? AND (rel GLOB 'calls_*' OR rel IN
               ('feign_calls','webclient_calls','grpc_calls','ts_http','java_http','reads_table'))""",
            scope,
        )
    }
    for client in sorted(clients):
        seen, frontier = {client}, [client]
        while frontier:
            following = []
            for node, _, (path, _, _, rel, _) in adjacent(db, frontier):
                if rel in CODE and scope[0] <= path < scope[1] and node not in seen:
                    seen.add(node)
                    following.append(node)
            frontier = following
        for node in sorted(seen & providers.keys() - {client}):
            path, line = providers[node]
            yield ["edges", path, node, "internally_calls", client, line]


def export(db, root, repository, *, excerpts=False, source=False):
    """Serialize one checkout at its indexed commit."""
    engine.require_current_index(db)
    if source and not context.active(db):
        raise ValueError("Index with --code before publishing source")
    prefix = repository + "/"
    row = db.execute("SELECT head FROM revisions WHERE prefix=?", (prefix,)).fetchone()
    if not REPOSITORY.fullmatch(repository) or not row:
        raise ValueError("Index the parent folder with --git and name one checkout")
    scope = (prefix, prefix[:-1] + "0")
    rows = []
    lines = set()
    resolved = {
        (path, src, *json.loads(symbol), line)
        for path, symbol, src, line in db.execute(
            "SELECT path,symbol,node,line FROM bindings WHERE role='svc_derived' AND path>=? AND path<?",
            scope,
        )
    }
    for path, src, rel, dst, line in db.execute(
        "SELECT DISTINCT path,src,rel,dst,line FROM edges WHERE path>=? AND path<? ORDER BY 1,5,2,3,4", scope
    ):
        if rel not in RELATIONS or (path, src, rel, dst, line) in resolved:
            continue
        rows.append(["edges", path, src, rel, dst, line])
        if excerpts or path.endswith(".depvoyage.jsonl"):
            lines.add((path, line))
    for path, symbol, role, node, line in db.execute(
        "SELECT DISTINCT path,symbol,role,node,line FROM bindings WHERE path>=? AND path<? ORDER BY 1,5,3,2,4",
        scope,
    ):
        if ROLES.fullmatch(role) and role != "svc_derived":
            rows.append(["bindings", path, symbol, role, node, line])
    rows.extend(internal_calls(db, scope))
    for path, digest, error in db.execute(
        "SELECT path,digest,error FROM files WHERE path>=? AND path<? ORDER BY path", scope
    ):
        rows.append(["files", path, digest, error])
    for path, line in sorted(lines):
        body = db.execute("SELECT body FROM excerpts WHERE path=? AND line=?", (path, line)).fetchone()
        if body:
            rows.append(["excerpts", path, line, body[0]])
    defined = set()
    occurrences = db.execute(
        """SELECT DISTINCT path,line,col,symbol,role FROM occurrences WHERE path>=? AND path<?
           AND role IN ('definition','reference','implementation') ORDER BY path,line,col,symbol,role""",
        scope,
    ).fetchall()
    for _, _, _, symbol, role in occurrences:
        if role == "definition":
            defined.add(java_context.symbol_key(symbol))
    for path, line, col, symbol, role in occurrences:
        key = java_context.symbol_key(symbol)
        # Uses inside one repository add bulk without helping other teams.
        if key and (source or role != "reference" or key not in defined):
            rows.append(["occurrences", path, line, col, symbol, role])
    for path, commit, at, subject in db.execute(
        "SELECT path,commit_id,at,subject FROM history WHERE path>=? AND path<? ORDER BY path,at DESC,commit_id",
        scope,
    ):
        rows.append(["history", path, commit, at, subject if source else None])
    if source:
        for fact in db.execute(
            "SELECT path,start,end,kind,name FROM regions WHERE path>=? AND path<? ORDER BY path,start,end,name",
            scope,
        ):
            rows.append(["regions", *fact])
        for fact in db.execute(
            """SELECT path,start,header,body FROM chunks JOIN code_search ON code_search.rowid=id
               WHERE path>=? AND path<? ORDER BY path,start""",
            scope,
        ):
            rows.append(["source", *fact])
    header = {
        "format": FORMAT,
        "index_format": engine.INDEX_FORMAT,
        "repository": repository,
        "revision": row[0],
        **commit_info(root, repository, row[0]),
        "rows": len(rows),
    }
    stream = io.BytesIO()
    # A fixed timestamp makes the same commit produce the same bytes.
    with gzip.GzipFile(fileobj=stream, mode="wb", mtime=0) as archive:
        for item in [header, *rows]:
            archive.write(json.dumps(item, separators=(",", ":"), sort_keys=True).encode() + b"\n")
    return stream.getvalue()


def load(payload):
    """Validate every row before it can reach a shared graph."""
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(payload)) as archive:
            data = archive.read(MAX_PAYLOAD + 1)
    except (OSError, EOFError) as exc:
        raise ValueError("Damaged bundle") from exc
    if len(data) > MAX_PAYLOAD:
        raise ValueError("Expanded bundle is too large")
    lines = data.split(b"\n")
    if lines.pop() != b"":
        raise ValueError("Truncated bundle")
    header = json.loads(lines[0], object_pairs_hook=unique)
    if (
        not isinstance(header, dict)
        or set(header)
        != {"format", "index_format", "repository", "revision", "committed_at", "parents", "rows"}
        or not isinstance(header["parents"], list)
        or any(not text(parent) or not REVISION.fullmatch(parent) for parent in header["parents"])
        or header["format"] != FORMAT
        or not text(header["repository"])
        or not REPOSITORY.fullmatch(header["repository"])
        or not text(header["revision"])
        or not REVISION.fullmatch(header["revision"])
        or type(header["committed_at"]) is not int
        or header["committed_at"] < 0
        or header["rows"] != len(lines) - 1
    ):
        raise ValueError("Invalid bundle header")
    if header["index_format"] != engine.INDEX_FORMAT:
        raise ValueError("Bundle uses another index format")
    prefix = header["repository"] + "/"
    widths = {
        "files": 3,
        "edges": 5,
        "bindings": 5,
        "excerpts": 3,
        "occurrences": 5,
        "history": 4,
        "regions": 5,
        "source": 4,
    }
    rows = {kind: [] for kind in widths}
    for line in lines[1:]:
        item = json.loads(line)
        if not isinstance(item, list) or not item or item[0] not in rows:
            raise ValueError("Unknown bundle row")
        kind, *values = item
        valid = len(values) == widths[kind]
        if valid:
            path = values[0]
            valid = text(path, 4096) and path.startswith(prefix) and ".." not in path.split("/")
        if valid and kind == "files":
            valid = text(values[1], 64, True) and (values[2] is None or text(values[2], 400))
        elif valid and kind == "edges":
            valid = (
                text(values[1])
                and (values[2] in RELATIONS or values[2] == "internally_calls")
                and text(values[3])
                and type(values[4]) is int
                and values[4] > 0
            )
        elif valid and kind == "bindings":
            valid = (
                text(values[1], 16384, True)
                and text(values[2], 64)
                and bool(ROLES.fullmatch(values[2]))
                and values[2] != "svc_derived"
                and text(values[3], 4096, True)
                and type(values[4]) is int
                and (
                    not values[2].startswith("java_")
                    or (values[4] > 0 and re.fullmatch(r"[1-9]\d{0,8}", values[1]))
                )
            )
        elif valid and kind == "occurrences":
            valid = (
                all(type(v) is int and v >= 0 for v in values[1:3])
                and text(values[3], 4096)
                and values[4] in ("definition", "reference", "implementation")
            )
        elif valid and kind == "history":
            valid = (
                text(values[1], 64)
                and bool(REVISION.fullmatch(values[1]))
                and type(values[2]) is int
                and 0 <= values[2] < 2**33
                and (values[3] is None or text(values[3], 200, True))
            )
        elif valid and kind == "regions":
            valid = (
                all(type(v) is int and v > 0 for v in values[1:3])
                and text(values[3], 64)
                and (values[4] is None or text(values[4], empty=True))
            )
        elif valid and kind == "source":
            valid = type(values[1]) is int and values[1] > 0 and text(values[2], 8192, True)
            valid = valid and text(values[3], 4 * 1024 * 1024, True)
        elif valid:
            valid = type(values[1]) is int and text(values[2], 400, True)
        if not valid:
            raise ValueError("Invalid bundle row")
        rows[kind].append(tuple(values))
    if len({row[0] for row in rows["files"]}) != len(rows["files"]):
        raise ValueError("Duplicate file row")
    # Observations are read from a bounded manifest line at query time.
    from depvoyage.extractors import manifest

    citations = {(path, line): body for path, line, body in rows["excerpts"]}
    if len(citations) != len(rows["excerpts"]):
        raise ValueError("Duplicate excerpt row")
    for path, src, rel, dst, line in rows["edges"]:
        if rel in OBSERVATIONS:
            body = citations.get((path, line), "")
            if not path.endswith(".depvoyage.jsonl") or list(manifest(path, body)) != [(src, rel, dst, 1)]:
                raise ValueError("Expected matching observation and citation")
    # Structured symbols feed the resolvers, so reject malformed JSON here.
    for _, symbol, role, _, _ in rows["bindings"]:
        size = {"svc_url": 4, "svc_topic": 3, "svc_env": 2, "rpc_client": 3, "rpc_register": 2}.get(role)
        if size:
            value = json.loads(symbol)
            optional = role in ("svc_url", "svc_topic")
            if (
                not isinstance(value, list)
                or len(value) != size
                or not all(isinstance(v, str) for v in (value[:-1] if optional else value))
                or not (value[-1] is None or isinstance(value[-1], str))
            ):
                raise ValueError("Invalid structured fact")
        elif role in ("deploy_selector", "deploy_workload"):
            value = json.loads(symbol)
            if (
                not isinstance(value, dict)
                or not value
                or not all(isinstance(v, str) for v in value.values())
            ):
                raise ValueError("Invalid structured fact")
        elif role == "svc_declared":
            value = json.loads(symbol, object_pairs_hook=unique)
            if (
                not isinstance(value, dict)
                or not text(value.get("path"))
                or not value["path"].startswith(prefix)
            ):
                raise ValueError("A repository can only declare services below its own folder")
            relative = dict(value, path=value["path"][len(prefix) :].rstrip("/") or ".")
            services.declarations(prefix + services.FILE, json.dumps({"services": [relative]}), [])
    return header, rows


def message(payload, kind=FORMAT):
    return kind.encode() + b"\n" + hashlib.sha256(payload).digest()


def seal(payload, key_id, private, kind=FORMAT):
    signature = base64.b64encode(private.sign(message(payload, kind))).decode()
    return json.dumps({"key": key_id, "signature": signature}).encode() + b"\n" + payload


def policy_file(path):
    """Keys and webhook settings change through atomic replacement, without a restart."""
    with path.open() as handle:
        check_file(os.fstat(handle.fileno()))
        policy = json.load(handle, object_pairs_hook=unique)
    if (
        not isinstance(policy, dict)
        or not isinstance(policy.get("keys"), dict)
        or set(policy) - {"keys", "github", "gitlab"}
    ):
        raise ValueError("Expected a keys mapping")
    return policy


def authenticate(policy, data, kind=FORMAT):
    """Verify the signature before reading the payload. A signature is valid for one kind only."""
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    if len(data) > MAX_BUNDLE:
        raise ValueError("Bundle is too large")
    line, separator, payload = data.partition(b"\n")
    if not separator or len(line) > 1024:
        raise PermissionError("Missing signature")
    try:
        envelope = json.loads(line, object_pairs_hook=unique)
        entry = policy["keys"][envelope["key"]]
        public = Ed25519PublicKey.from_public_bytes(base64.b64decode(entry["public_key"], validate=True))
        public.verify(base64.b64decode(envelope["signature"], validate=True), message(payload, kind))
        repositories = entry["repositories"]
    except (InvalidSignature, ValueError, KeyError, TypeError) as exc:
        raise PermissionError("Signature rejected") from exc
    if not isinstance(repositories, list):
        raise PermissionError("Signature rejected")
    return entry, payload


def permitted(entry, repository):
    if not any(isinstance(rule, str) and fnmatchcase(repository, rule) for rule in entry["repositories"]):
        raise PermissionError("This key cannot publish the repository")


def unseal(policy, data):
    """Return a validated bundle from a key that may publish it."""
    entry, payload = authenticate(policy, data)
    header, rows = load(payload)
    permitted(entry, header["repository"])
    return header, rows, payload


def deployment(environment, repository, revision, at=None):
    """Describe which commit an environment runs."""
    return json.dumps(
        {
            "environment": environment,
            "repository": repository,
            "revision": revision,
            "at": at or int(time.time()),
        },
        sort_keys=True,
    ).encode()


def read_deployment(policy, data):
    """A key needs an explicit environment list before it can record a deployment."""
    entry, payload = authenticate(policy, data, DEPLOYMENT)
    event = json.loads(payload, object_pairs_hook=unique)
    if (
        not isinstance(event, dict)
        or set(event) != {"environment", "repository", "revision", "at"}
        or not all(isinstance(event[k], str) for k in ("environment", "repository", "revision"))
        or not ENVIRONMENT.fullmatch(event["environment"])
        or not REPOSITORY.fullmatch(event["repository"])
        or not REVISION.fullmatch(event["revision"])
        or type(event["at"]) is not int
        or not 0 < event["at"] < time.time() + 300
    ):
        raise ValueError("Invalid deployment")
    permitted(entry, event["repository"])
    if event["environment"] not in entry.get("environments", ()):
        raise PermissionError("This key cannot record the environment")
    return event


class Store:
    """The same small schema on SQLite for one host or PostgreSQL for several."""

    def __init__(self, target):
        self.postgres = str(target).startswith(("postgresql://", "postgres://"))
        if self.postgres:
            import psycopg

            self.db = psycopg.connect(str(target), connect_timeout=10)
        else:
            path = Path(target)
            if not path.exists():
                path.touch(mode=0o600, exist_ok=False)
            check_file(path.stat(), private=True)
            self.db = sqlite3.connect(path, timeout=20, isolation_level=None)
        blob = "BYTEA" if self.postgres else "BLOB"
        with self.transaction() as run:
            if self.postgres:
                # Concurrent first starts must not race while creating tables.
                run("SELECT pg_advisory_xact_lock(7263941)")
            run("CREATE TABLE IF NOT EXISTS hub_state(id INTEGER PRIMARY KEY, sequence BIGINT NOT NULL)")
            run("INSERT INTO hub_state VALUES(1,0) ON CONFLICT(id) DO NOTHING")
            run(
                f"""CREATE TABLE IF NOT EXISTS hub_bundles(repository TEXT PRIMARY KEY, revision TEXT NOT NULL,
                    committed_at BIGINT NOT NULL, published_at TEXT NOT NULL, digest TEXT NOT NULL,
                    sequence BIGINT NOT NULL, body {blob})"""
            )
            run("CREATE INDEX IF NOT EXISTS hub_sequence ON hub_bundles(sequence)")
            run(
                """CREATE TABLE IF NOT EXISTS hub_pending(repository TEXT PRIMARY KEY, revision TEXT NOT NULL,
                   seen_at TEXT NOT NULL)"""
            )
            # Recent commits stay available so an environment can run behind the newest one.
            run(
                f"""CREATE TABLE IF NOT EXISTS hub_revisions(repository TEXT NOT NULL, revision TEXT NOT NULL,
                    committed_at BIGINT NOT NULL, published_at TEXT NOT NULL, digest TEXT NOT NULL,
                    body {blob} NOT NULL, PRIMARY KEY(repository,revision))"""
            )
            run(
                """CREATE TABLE IF NOT EXISTS hub_deployments(environment TEXT NOT NULL,
                   repository TEXT NOT NULL, revision TEXT NOT NULL, deployed_at BIGINT NOT NULL,
                   sequence BIGINT NOT NULL, PRIMARY KEY(environment,repository))"""
            )

    def close(self):
        self.db.close()

    def transaction(self):
        return Transaction(self)

    def put(self, header, payload, *, replace=False):
        """Keep the newest commit even when build jobs finish out of order."""
        digest = hashlib.sha256(payload).hexdigest()
        name = header["repository"]
        with self.transaction() as run:
            # This row lock orders sequence numbers by commit, so readers cannot skip one.
            sequence = run(
                "UPDATE hub_state SET sequence=sequence+1 WHERE id=1 RETURNING sequence"
            ).fetchone()[0]
            current = run(
                "SELECT digest,committed_at,body IS NULL,revision FROM hub_bundles WHERE repository=?",
                (name,),
            ).fetchone()
            status = "published"
            if current and not current[2] and current[0] == digest:
                status = "unchanged"
            elif (
                current
                and not replace
                and (
                    current[1] > header["committed_at"]
                    or (
                        current[1] == header["committed_at"]
                        and current[3] != header["revision"]
                        and current[3] not in header["parents"]
                    )
                )
            ):
                # Git timestamps have second precision. Never guess which tied revision won.
                # Keep the bundle in history for deployments and explicit --replace.
                status = "superseded"
            if status == "published":
                run(
                    """INSERT INTO hub_bundles VALUES(?,?,?,?,?,?,?) ON CONFLICT(repository) DO UPDATE SET
                       revision=excluded.revision,committed_at=excluded.committed_at,
                       published_at=excluded.published_at,digest=excluded.digest,
                       sequence=excluded.sequence,body=excluded.body""",
                    (name, header["revision"], header["committed_at"], now(), digest, sequence, payload),
                )
            kept = run(
                "SELECT digest FROM hub_revisions WHERE repository=? AND revision=?",
                (name, header["revision"]),
            ).fetchone()
            if not kept or kept[0] != digest:
                run(
                    """INSERT INTO hub_revisions VALUES(?,?,?,?,?,?) ON CONFLICT(repository,revision)
                       DO UPDATE SET published_at=excluded.published_at,digest=excluded.digest,
                       body=excluded.body""",
                    (name, header["revision"], header["committed_at"], now(), digest, payload),
                )
                # Environments that already run this commit can now load its facts.
                run(
                    "UPDATE hub_deployments SET sequence=? WHERE repository=? AND revision=?",
                    (sequence, name, header["revision"]),
                )
                run(
                    """DELETE FROM hub_revisions WHERE repository=? AND revision NOT IN
                       (SELECT revision FROM hub_deployments WHERE repository=?) AND revision NOT IN
                       (SELECT revision FROM hub_revisions WHERE repository=?
                        ORDER BY committed_at DESC,revision LIMIT ?)""",
                    (name, name, name, KEEP_REVISIONS),
                )
            if status != "superseded":
                run("DELETE FROM hub_pending WHERE repository=? AND revision=?", (name, header["revision"]))
        return status

    def pending(self, repository, revision, stamp=None):
        """Mark a pushed commit until its bundle arrives. The last good facts stay visible."""
        with self.transaction() as run:
            row = run(
                "SELECT revision,committed_at FROM hub_bundles WHERE repository=? AND body IS NOT NULL",
                (repository,),
            ).fetchone()
            if not row:
                return "unknown_repository"
            if row[0] == revision or (stamp is not None and stamp < row[1]):
                return "current"
            run(
                """INSERT INTO hub_pending VALUES(?,?,?) ON CONFLICT(repository) DO UPDATE SET
                   revision=excluded.revision,seen_at=excluded.seen_at""",
                (repository, revision, now()),
            )
        return "pending"

    def deploy(self, environment, repository, revision, at):
        """Record a rollout. An older or replayed event cannot replace a newer one."""
        with self.transaction() as run:
            sequence = run(
                "UPDATE hub_state SET sequence=sequence+1 WHERE id=1 RETURNING sequence"
            ).fetchone()[0]
            current = run(
                "SELECT revision,deployed_at FROM hub_deployments WHERE environment=? AND repository=?",
                (environment, repository),
            ).fetchone()
            if current and at <= current[1]:
                return "current" if current == (revision, at) else "superseded"
            run(
                """INSERT INTO hub_deployments VALUES(?,?,?,?,?) ON CONFLICT(environment,repository)
                   DO UPDATE SET revision=excluded.revision,deployed_at=excluded.deployed_at,
                   sequence=excluded.sequence""",
                (environment, repository, revision, at, sequence),
            )
            known = run(
                "SELECT 1 FROM hub_revisions WHERE repository=? AND revision=?", (repository, revision)
            ).fetchone()
        return "deployed" if known else "awaiting_facts"

    def remove(self, repository):
        with self.transaction() as run:
            sequence = run(
                "UPDATE hub_state SET sequence=sequence+1 WHERE id=1 RETURNING sequence"
            ).fetchone()[0]
            count = run(
                "UPDATE hub_bundles SET body=NULL,digest='',sequence=? WHERE repository=? AND body IS NOT NULL",
                (sequence, repository),
            ).rowcount
            run("DELETE FROM hub_pending WHERE repository=?", (repository,))
            run("DELETE FROM hub_revisions WHERE repository=?", (repository,))
            # An empty revision tells environment graphs to drop the repository too.
            run(
                "UPDATE hub_deployments SET revision='',sequence=? WHERE repository=?",
                (sequence, repository),
            )
        return bool(count)

    def changes(self, sequence, environment=None):
        with self.transaction() as run:
            if environment:
                return run(
                    """SELECT sequence,repository FROM hub_deployments
                       WHERE environment=? AND sequence>? ORDER BY sequence""",
                    (environment, sequence),
                ).fetchall()
            return run(
                "SELECT sequence,repository FROM hub_bundles WHERE sequence>? ORDER BY sequence", (sequence,)
            ).fetchall()

    def manifest(self, environment=None):
        """Compare identities even after a backup restore reuses sequence numbers."""
        with self.transaction() as run:
            if environment:
                rows = run(
                    """SELECT d.repository,d.sequence,d.revision,r.digest FROM hub_deployments d
                       LEFT JOIN hub_revisions r ON r.repository=d.repository AND r.revision=d.revision
                       WHERE d.environment=?""",
                    (environment,),
                ).fetchall()
            else:
                rows = run("SELECT repository,sequence,revision,digest FROM hub_bundles").fetchall()
        return {name: [seq, revision, digest] for name, seq, revision, digest in rows}

    def awaiting(self, environment):
        """List deployed commits whose facts have not arrived."""
        with self.transaction() as run:
            rows = run(
                """SELECT d.repository,d.revision FROM hub_deployments d LEFT JOIN hub_revisions r
                   ON r.repository=d.repository AND r.revision=d.revision
                   WHERE d.environment=? AND d.revision!='' AND r.revision IS NULL""",
                (environment,),
            ).fetchall()
        return dict(rows)

    def bundle(self, repository, environment=None):
        with self.transaction() as run:
            if environment:
                return run(
                    """SELECT d.revision,r.published_at,d.sequence,r.body FROM hub_deployments d
                       LEFT JOIN hub_revisions r ON r.repository=d.repository AND r.revision=d.revision
                       WHERE d.environment=? AND d.repository=?""",
                    (environment, repository),
                ).fetchone()
            return run(
                "SELECT revision,published_at,sequence,body FROM hub_bundles WHERE repository=?",
                (repository,),
            ).fetchone()

    def status(self):
        with self.transaction() as run:
            waiting = {
                name: {"revision": revision, "seen_at": seen}
                for name, revision, seen in run(
                    "SELECT repository,revision,seen_at FROM hub_pending"
                ).fetchall()
            }
            rows = run(
                """SELECT repository,revision,published_at,sequence FROM hub_bundles
                   WHERE body IS NOT NULL ORDER BY repository"""
            ).fetchall()
            deployed = {}
            for environment, name, revision in run(
                """SELECT environment,repository,revision FROM hub_deployments WHERE revision!=''
                   ORDER BY environment,repository"""
            ).fetchall():
                deployed.setdefault(environment, {})[name] = revision
        return {
            "repositories": [
                {"repository": r, "revision": v, "published_at": p, "sequence": s, "pending": waiting.get(r)}
                for r, v, p, s in rows
            ],
            "pending": waiting,
            "deployments": deployed,
        }


class Transaction:
    def __init__(self, store):
        self.store = store

    def __enter__(self):
        self.cursor = self.store.db.cursor()
        if not self.store.postgres:
            self.cursor.execute("BEGIN IMMEDIATE")
        return self.run

    def run(self, sql, params=()):
        if self.store.postgres:
            return self.cursor.execute(sql.replace("?", "%s"), params or None)
        return self.cursor.execute(sql, params)

    def __exit__(self, kind, value, trace):
        if self.store.postgres:
            self.store.db.rollback() if kind else self.store.db.commit()
        else:
            self.cursor.execute("ROLLBACK" if kind else "COMMIT")
        self.cursor.close()


def now():
    return datetime.now(timezone.utc).isoformat()


# Losing the store must abort the refresh, not reject every repository.
STORE_ERRORS: tuple = (sqlite3.OperationalError, OSError, MemoryError)
try:
    import psycopg

    STORE_ERRORS += (psycopg.OperationalError,)
except ImportError:
    pass


def prepare(path, environment=None, source=False):
    """Create an empty graph, or replace one built for other settings."""
    if path.exists():
        check_file(path.stat(), private=True)
        with closing(sqlite3.connect(path, timeout=20)) as db:
            try:
                engine.require_current_index(db)
                if db.execute("SELECT value FROM metadata WHERE key='mode'").fetchone() != ("hub",):
                    raise PermissionError("Refusing to replace an index created by another command")
                used = db.execute("SELECT value FROM metadata WHERE key='hub_environment'").fetchone()
                if used != (environment or "",):
                    raise PermissionError("This graph belongs to another environment")
                if context.active(db) == source:
                    return
            except ValueError:
                if db.execute("SELECT name FROM sqlite_master WHERE name='metadata'").fetchone():
                    mode = db.execute("SELECT value FROM metadata WHERE key='mode'").fetchone()
                    if mode != ("hub",):
                        raise PermissionError("Refusing to replace an unrelated index") from None
                else:
                    raise PermissionError("Refusing to replace an unrelated file") from None
    with TemporaryDirectory(dir=path.parent) as temp:
        pending = Path(temp) / "graph"
        pending.touch(mode=0o600)
        empty = Path(temp) / "empty"
        empty.mkdir()
        with closing(sqlite3.connect(pending)) as db:
            engine.index(db, empty, code=source)
            with db:
                db.execute("INSERT OR REPLACE INTO metadata VALUES('mode','hub')")
                db.execute("INSERT OR REPLACE INTO metadata VALUES('hub_sequence','0')")
                db.execute(
                    "INSERT OR REPLACE INTO metadata VALUES('hub_environment',?)", (environment or "",)
                )
                # Builders do not report skipped files. Say unknown instead of zero.
                db.execute("DELETE FROM metadata WHERE key='skipped'")
        for suffix in ("-wal", "-shm"):
            Path(str(path) + suffix).unlink(missing_ok=True)
        pending.replace(path)
    with closing(sqlite3.connect(path)) as db:
        db.execute("PRAGMA journal_mode=WAL")


def clear(db, repository):
    prefix = repository + "/"
    scope = (prefix, prefix[:-1] + "0")
    for (path,) in db.execute("SELECT DISTINCT path FROM chunks WHERE path>=? AND path<?", scope).fetchall():
        context.clear(db, path)
    for table in (
        "files",
        "edges",
        "bindings",
        "words",
        "excerpts",
        "concepts",
        "regions",
        "occurrences",
        "history",
    ):
        db.execute(f"DELETE FROM {table} WHERE path>=? AND path<?", scope)
    db.execute("DELETE FROM revisions WHERE prefix=?", (prefix,))


def apply(db, header, rows):
    clear(db, header["repository"])
    db.executemany("INSERT INTO files VALUES(?,?,?)", rows["files"])
    db.executemany("INSERT OR IGNORE INTO excerpts VALUES(?,?,?)", rows["excerpts"])
    db.executemany("INSERT INTO bindings VALUES(?,?,?,?,?)", rows["bindings"])
    for row in rows["edges"]:
        engine.store_edge(db, *row)
    prefix = header["repository"] + "/"
    db.execute("INSERT INTO revisions VALUES(?,?)", (prefix, header["revision"]))
    db.executemany("INSERT INTO history VALUES(?,?,?,?)", rows["history"])
    db.executemany("INSERT INTO regions VALUES(?,?,?,?,?)", rows["regions"])
    db.executemany(
        "INSERT INTO occurrences VALUES(?,?,?,?,?,?,?)",
        ((prefix, header["revision"], *row) for row in rows["occurrences"]),
    )
    if rows["occurrences"]:
        java_context.link_symbols(db, prefix)
    if context.active(db):
        indexed = context.trigrams(db)
        for path, start, title, body in rows["source"]:
            context.store(db, path, start, title, body, indexed)
        if rows["source"]:
            for path in sorted({row[0] for row in rows["occurrences"]}):
                java_context.link_calls(db, prefix, header["revision"], path)


def sync(store, path, environment=None, source=False):
    """Apply changed repositories in one transaction. Skip a bad bundle, keep its old facts."""
    if environment and not ENVIRONMENT.fullmatch(environment):
        raise ValueError("Expected a lowercase environment name")
    prepare(path, environment, source)
    report = {"applied": [], "removed": [], "rejected": {}}
    with closing(sqlite3.connect(path, timeout=20)) as db:
        with db:
            db.execute("BEGIN IMMEDIATE")
            metadata = dict(db.execute("SELECT key,value FROM metadata"))
            previous = json.loads(metadata.get("hub_manifest", "{}"))
            manifest = store.manifest(environment)
            sequence = max((row[0] for row in manifest.values()), default=0)
            times = json.loads(metadata.get("checkout_times", "{}"))
            rejected = json.loads(metadata.get("hub_rejected", "{}"))
            # Reconcile deletions absent from the restored store, even without tombstones.
            missing = (set(times) | set(previous) | set(rejected)) - manifest.keys()
            changed = [name for name, row in manifest.items() if previous.get(name) != row]

            def merge(names):
                """Apply repositories and refresh shared links inside one savepoint."""
                applied, removed = {}, []
                db.execute("SAVEPOINT merge")
                try:
                    for repository in names:
                        if repository in missing:
                            clear(db, repository)
                            removed.append(repository)
                            continue
                        bundle = store.bundle(repository, environment)
                        if not bundle or bundle[2] != manifest[repository][0]:
                            raise sqlite3.OperationalError("Publication changed during sync. Retry.")
                        revision, published, _, body = bundle
                        if body is None and environment and revision:
                            continue  # The deployed commit has no facts yet. Report it as stale.
                        if body is None:
                            clear(db, repository)
                            removed.append(repository)
                        else:
                            apply(db, *load(bytes(body)))
                            applied[repository] = published
                    for _, resolve in engine.RESOLVERS:
                        resolve(db)
                except Exception:
                    db.execute("ROLLBACK TO merge")
                    raise
                finally:
                    db.execute("RELEASE merge")
                for repository in removed:
                    times.pop(repository, None)
                times.update(applied)
                for repository in [*applied, *removed]:
                    rejected.pop(repository, None)
                report["applied"].extend(applied)
                report["removed"].extend(removed)

            names = sorted(missing) + sorted(changed, key=lambda name: manifest[name][0])
            if names:
                try:
                    merge(names)
                except STORE_ERRORS:
                    raise
                except Exception:
                    # Isolate the bundle that cannot be merged. The others still advance.
                    for repository in names:
                        try:
                            merge([repository])
                        except STORE_ERRORS:
                            raise
                        except Exception as exc:
                            rejected[repository] = str(exc)[:200] or type(exc).__name__
            waiting = store.awaiting(environment) if environment else store.status()["pending"]
            report["rejected"] = rejected
            report["pending"] = len(waiting)
            token = metadata.get("generation")
            if names or waiting != json.loads(metadata.get("hub_pending", "{}")) or not token:
                token = change_evidence.generation()
            db.executemany(
                "INSERT OR REPLACE INTO metadata VALUES(?,?)",
                {
                    "generation": token,
                    "hub_sequence": str(sequence),
                    "hub_manifest": json.dumps(manifest),
                    "hub_synced_at": now(),
                    "checkout_times": json.dumps(times),
                    "hub_rejected": json.dumps(rejected),
                    "hub_pending": json.dumps(waiting),
                    "refreshed_at": now()
                    if report["applied"] or report["removed"]
                    else metadata["refreshed_at"],
                }.items(),
            )
    report["sequence"] = sequence
    return report


def hook(policy, headers, body, provider):
    """Return repository, commit and time from an authenticated push event."""
    settings = policy.get(provider)
    if not isinstance(settings, dict):
        raise PermissionError("Webhook is not configured")
    secret_path = Path(settings["secret_file"])
    check_file(secret_path.stat(), private=True)
    secret = secret_path.read_bytes().strip()
    if len(secret) < 16:
        raise PermissionError("Use a longer webhook secret")
    if provider == "github":
        expected = "sha256=" + hmac.new(secret, body, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(expected.encode(), headers.get("x-hub-signature-256", "").encode()):
            raise PermissionError("Signature rejected")
        if headers.get("x-github-event") != "push":
            return None
    elif not hmac.compare_digest(secret, headers.get("x-gitlab-token", "").encode()):
        raise PermissionError("Token rejected")
    event = json.loads(body)
    if provider == "github":
        full, branch = event["repository"]["full_name"], event["repository"]["default_branch"]
        revision, stamp = event["after"], (event.get("head_commit") or {}).get("timestamp")
    else:
        if event.get("object_kind") != "push":
            return None
        full, branch = event["project"]["path_with_namespace"], event["project"]["default_branch"]
        revision = event.get("checkout_sha") or "0" * 40
        commits = event.get("commits") or [{}]
        stamp = commits[-1].get("timestamp")
    if event["ref"] != "refs/heads/" + branch or set(revision) == {"0"}:
        return None
    names = settings.get("repositories", {})
    owner, _, name = full.rpartition("/")
    name = names.get(full) or (name if owner in settings.get("organizations", ()) else None)
    if not name:
        return None
    if not REVISION.fullmatch(revision) or not REPOSITORY.fullmatch(name):
        raise ValueError("Invalid push event")
    seconds = int(datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()) if stamp else None
    return name, revision, seconds


class Application:
    """Accept signed bundles and push events. Queries stay on the MCP gateway."""

    def __init__(self, target, policy):
        self.target, self.policy = target, policy
        self.slots = None

    def handle(self, path, headers, body):
        policy = policy_file(self.policy)
        with closing(Store(self.target)) as store:
            if path == "/v1/bundles":
                header, _, payload = unseal(policy, body)
                status = store.put(header, payload)
                return (200 if status != "superseded" else 409), {
                    "status": status,
                    "repository": header["repository"],
                    "revision": header["revision"],
                }
            if path == "/v1/deployments":
                event = read_deployment(policy, body)
                return 200, {"status": store.deploy(**event)}
            event = hook(policy, headers, body, path.rpartition("/")[2])
            return 202, {"status": store.pending(*event) if event else "ignored"}

    async def __call__(self, scope, receive, send):
        from depvoyage.http_gateway import respond

        if scope["type"] != "http":
            raise ValueError("HTTP only")
        path, method = scope["path"], scope["method"]
        if path == "/healthz" and method == "GET":
            return await respond(send, 200, {"status": "ok"})
        if path not in ("/v1/bundles", "/v1/deployments", "/v1/webhooks/github", "/v1/webhooks/gitlab"):
            return await respond(send, 404)
        if method != "POST":
            return await respond(send, 405, headers=[(b"allow", b"POST")])
        limit = MAX_BUNDLE if path == "/v1/bundles" else MAX_HOOK
        headers = {k.decode("latin1").lower(): v.decode("latin1") for k, v in scope["headers"]}

        async def read():
            data = bytearray()
            while True:
                part = await receive()
                if part["type"] != "http.request":
                    raise ValueError("Disconnected")
                data.extend(part.get("body", b""))
                if len(data) > limit:
                    raise OverflowError
                if not part.get("more_body"):
                    return bytes(data)

        # Python 3.9 binds a semaphore to the loop that exists when it is created.
        if self.slots is None:
            self.slots = asyncio.Semaphore(4)
        async with self.slots:
            try:
                body = await asyncio.wait_for(read(), timeout=60)
                status, reply = await asyncio.to_thread(self.handle, path, headers, body)
            except OverflowError:
                return await respond(send, 413)
            except PermissionError:
                return await respond(send, 403, {"error": "Not accepted"})
            except (
                ValueError,
                KeyError,
                TypeError,
                AttributeError,
                EOFError,
                gzip.BadGzipFile,
                asyncio.TimeoutError,
            ):
                return await respond(send, 400, {"error": "Invalid request"})
            except Exception as exc:
                print(json.dumps({"error": type(exc).__name__, "path": path}), file=sys.stderr, flush=True)
                return await respond(send, 503, {"error": "Store unavailable"})
        return await respond(send, status, reply)


def push(url, data, path="/v1/bundles"):
    """Send one signed message. Never follow a redirect."""
    parts = urlsplit(url)
    local = parts.hostname in ("127.0.0.1", "localhost", "::1")
    if (
        parts.scheme != "https"
        and not (parts.scheme == "http" and local)
        or parts.username
        or not parts.hostname
    ):
        raise ValueError("Use an HTTPS hub URL")
    kind = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
    with closing(kind(parts.hostname, parts.port, timeout=60)) as connection:
        connection.request("POST", parts.path or path, data, {"Content-Type": "application/octet-stream"})
        response = connection.getresponse()
        body = response.read(65536)
    if response.status not in (200, 409):
        raise ValueError(f"Hub returned HTTP {response.status}")
    return json.loads(body)


def private_key(path):
    from cryptography.hazmat.primitives.serialization import load_pem_private_key

    check_file(path.stat(), private=True)
    return load_pem_private_key(path.read_bytes(), None)


def keygen(path):
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

    key = Ed25519PrivateKey.generate()
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(
            key.private_bytes(
                serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
            )
        )
    raw = key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    return base64.b64encode(raw).decode()


def main():
    parser = argparse.ArgumentParser(prog="depvoyage-hub", description=__doc__.partition("\n")[0])
    commands = parser.add_subparsers(dest="command", required=True)
    item = commands.add_parser("keygen", help="Create a signing key and print its public half")
    item.add_argument("path", type=Path)
    item = commands.add_parser("export", help="Write one signed repository bundle")
    item.add_argument("--db", type=Path, required=True)
    item.add_argument("--root", type=Path, required=True, help="Parent folder that contains the checkout")
    item.add_argument("--repository", required=True)
    item.add_argument("--key", type=Path, required=True)
    item.add_argument("--key-id", required=True)
    item.add_argument("--excerpts", action="store_true", help="Include cited source lines")
    item.add_argument(
        "--source", action="store_true", help="Include searchable source, symbols and commit subjects"
    )
    item.add_argument("--output", type=Path, required=True)
    item = commands.add_parser("deploy", help="Record which commit an environment runs")
    item.add_argument("--environment", required=True)
    item.add_argument("--repository", required=True)
    item.add_argument("--revision", required=True)
    item.add_argument("--url", help="Send a signed event to the hub")
    item.add_argument("--key", type=Path)
    item.add_argument("--key-id")
    item.add_argument("--store", default=os.environ.get("DEPVOYAGE_STORE"), help="Write directly as operator")
    item = commands.add_parser("push", help="Send a signed bundle to a hub")
    item.add_argument("bundle", type=Path)
    item.add_argument("--url", required=True)
    for name, help_text in (
        ("ingest", "Verify and store a bundle from disk"),
        ("sync", "Apply stored changes to a local graph"),
        ("status", "List stored repositories"),
        ("remove", "Withdraw one repository"),
        ("serve", "Accept bundles and webhooks over HTTP"),
    ):
        item = commands.add_parser(name, help=help_text)
        item.add_argument(
            "--store", default=os.environ.get("DEPVOYAGE_STORE"), help="SQLite path or postgresql:// URL"
        )
        if name in ("ingest", "serve"):
            item.add_argument("--policy", type=Path, required=True)
        if name == "ingest":
            item.add_argument("bundle", type=Path)
            item.add_argument(
                "--replace", action="store_true", help="Accept an older commit, such as a rollback"
            )
        if name == "sync":
            item.add_argument("--db", type=Path, required=True)
            item.add_argument("--interval", type=int, default=0, help="Repeat every number of seconds")
            item.add_argument("--environment", help="Build the graph of commits deployed to this environment")
            item.add_argument("--source", action="store_true", help="Keep published source searchable")
        if name == "remove":
            item.add_argument("repository")
        if name == "serve":
            item.add_argument("--host", default="127.0.0.1")
            item.add_argument("--port", type=int, default=8178)
    args = parser.parse_args()
    os.umask(0o077)
    if args.command == "keygen":
        print(keygen(args.path))
        return 0
    if args.command == "export":
        with closing(sqlite3.connect(args.db.resolve(strict=True).as_uri() + "?mode=ro", uri=True)) as db:
            payload = export(
                db, args.root.resolve(), args.repository, excerpts=args.excerpts, source=args.source
            )
        args.output.write_bytes(seal(payload, args.key_id, private_key(args.key)))
        print(json.dumps({"bytes": args.output.stat().st_size, "repository": args.repository}))
        return 0
    if args.command == "push":
        reply = push(args.url, args.bundle.read_bytes())
        print(json.dumps(reply))
        return 0
    if args.command == "deploy" and args.url:
        if not args.key or not args.key_id:
            parser.error("--url requires --key and --key-id")
        event = deployment(args.environment, args.repository, args.revision)
        data = seal(event, args.key_id, private_key(args.key), DEPLOYMENT)
        print(json.dumps(push(args.url, data, "/v1/deployments")))
        return 0
    if not args.store:
        parser.error("Set --store or DEPVOYAGE_STORE")
    if args.command == "serve":
        import uvicorn

        policy_file(args.policy)
        with closing(Store(args.store)):
            pass
        uvicorn.run(
            Application(args.store, args.policy),
            host=args.host,
            port=args.port,
            lifespan="off",
            proxy_headers=False,
            access_log=False,
            limit_concurrency=64,
            ws="none",
        )
        return 0
    if args.command == "sync":
        while True:
            try:
                with closing(Store(args.store)) as store:
                    print(json.dumps(sync(store, args.db, args.environment, args.source)), flush=True)
            except Exception as exc:
                # Readers keep the last committed graph while the store is unavailable.
                print(json.dumps({"error": type(exc).__name__, "stale": True}), file=sys.stderr, flush=True)
                if not args.interval:
                    return 1
            if not args.interval:
                return 0
            time.sleep(args.interval)
    with closing(Store(args.store)) as store:
        if args.command == "ingest":
            header, _, payload = unseal(policy_file(args.policy), args.bundle.read_bytes())
            print(json.dumps({"status": store.put(header, payload, replace=args.replace)}))
        elif args.command == "deploy":
            event = json.loads(deployment(args.environment, args.repository, args.revision))
            if (
                not ENVIRONMENT.fullmatch(args.environment)
                or not REPOSITORY.fullmatch(args.repository)
                or not REVISION.fullmatch(args.revision)
            ):
                parser.error("Expected an environment, a repository and a full commit ID")
            print(json.dumps({"status": store.deploy(**event)}))
        elif args.command == "remove":
            print(json.dumps({"removed": store.remove(args.repository)}))
        else:
            print(json.dumps(store.status(), indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
