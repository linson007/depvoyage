"""Opt-in source retention. Readers use the same folder-scoped files as graph queries."""

from bisect import bisect_right
import heapq
import re
import sqlite3
from datetime import datetime, timezone
from contextlib import closing
from urllib.parse import urlsplit

from depvoyage import semantic
from depvoyage.relations import OBSERVATIONS, PUBLISHERS, SUBSCRIBERS, TABLE_READS, TABLE_WRITES

SIZE = 16
SUFFIXES = (".py", ".java", ".go", ".ts", ".js", ".mjs", ".tsx", ".kt", ".proto", ".jsx", ".cjs")
CONFIGURATION = (".yml", ".yaml", ".properties", ".toml", ".json", ".xml", ".gradle", ".kts", ".txt", ".mod")
SEARCHABLE = SUFFIXES + CONFIGURATION + (".sql", ".graphql", ".graphqls", ".gql", ".avsc")
REDACTED = "[redacted]"
SECRET = r"pass(?:word|wd|phrase)?|pwd|secret|token|credentials?|api[-_.]?key|access[-_.]?key|private[-_.]?key|authorization"
SECRET_KEY = re.compile(
    rf"""^(\s*(?:-\s*)?["']?[\w./-]*(?:{SECRET})[\w./-]*["']?\s*[:=]\s*)(.*)$""", re.IGNORECASE
)
SECRET_NAME = re.compile(rf"""^\s*(?:-\s*)?["']?name["']?\s*[:=]\s*["']?[\w.-]*(?:{SECRET})""", re.IGNORECASE)
VALUE_KEY = re.compile(r"""^(\s*(?:-\s*)?["']?value["']?\s*[:=]\s*)(.*)$""", re.IGNORECASE)
INLINE_SECRET = re.compile(
    rf"""(["'](?:[\w.-]*(?:{SECRET})[\w.-]*)["']\s*:\s*)("[^"]*"|'[^']*')""", re.IGNORECASE
)
XML_SECRET = re.compile(rf"""(<([\w.-]*(?:{SECRET})[\w.-]*)>)[^<]+(</)""", re.IGNORECASE)
SQL_SECRET = re.compile(r"""(\b(?:PASSWORD|IDENTIFIED\s+BY)\s+(?:'))[^']*(')""", re.IGNORECASE)
URL_SECRET = re.compile(r"""(://[^\s/:@"']*:)[^\s/@"']+(@)""")
REFERENCE = re.compile(r"""["']?(?:\$\{[^}:]*\}|\{\{.*\}\})["']?,?|["']{2},?|""")


def redact(path, source):
    """Hide likely credentials in configuration and schemas. Keep every line in place."""
    if path.endswith(SUFFIXES):
        return source
    if re.search(r"^kind:\s*[\"']?Secret\b", source, re.MULTILINE) or "PRIVATE KEY-----" in source:
        return "\n".join(REDACTED for _ in source.split("\n"))
    result = []
    block = None
    named = False
    for line in source.split("\n"):
        indent = len(line) - len(line.lstrip())
        if block is not None and (not line.strip() or indent > block):
            result.append(REDACTED if line.strip() else line)
            continue
        block = None
        match = SECRET_KEY.match(line) or (VALUE_KEY.match(line) if named else None)
        if match and not REFERENCE.fullmatch(match[2].strip()):
            line = match[1] + REDACTED
            block = indent
        elif match and not match[2].strip():
            block = indent
        named = bool(SECRET_NAME.match(line))
        line = INLINE_SECRET.sub(r"\1" + REDACTED, line)
        line = XML_SECRET.sub(r"\1" + REDACTED + r"\3", line)
        line = SQL_SECRET.sub(r"\1" + REDACTED + r"\2", line)
        result.append(URL_SECRET.sub(r"\1" + REDACTED + r"\2", line))
    return "\n".join(result)


def trigrams(db):
    return bool(db.execute("SELECT 1 FROM sqlite_master WHERE name='code_trigrams'").fetchone())


def configure(db, enabled):
    if enabled:
        db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS code_search USING fts5(header, body)")
        if not trigrams(db):
            try:
                db.execute("""CREATE VIRTUAL TABLE code_trigrams USING fts5(
                         header, body, content='', tokenize='trigram case_sensitive 1')""")
            except sqlite3.OperationalError as exc:
                if "tokenizer" not in str(exc):
                    raise
            else:
                db.execute(
                    "INSERT INTO code_trigrams(rowid,header,body) SELECT rowid,header,body FROM code_search"
                )
    db.execute("INSERT OR REPLACE INTO metadata VALUES('source_search',?)", (str(int(enabled)),))


def active(db):
    return db.execute("SELECT value FROM metadata WHERE key='source_search'").fetchone() == ("1",)


def clear(db, path=None):
    if active(db):
        if trigrams(db):
            if path is None:
                db.execute("INSERT INTO code_trigrams(code_trigrams) VALUES('delete-all')")
            else:
                db.execute(
                    """INSERT INTO code_trigrams(code_trigrams,rowid,header,body)
                    SELECT 'delete',id,header,body FROM chunks JOIN code_search ON code_search.rowid=id
                    WHERE path=?""",
                    (path,),
                )
        if path is None:
            db.execute("DELETE FROM code_search")
            db.execute("DELETE FROM chunks")
        else:
            db.execute("DELETE FROM code_search WHERE rowid IN (SELECT id FROM chunks WHERE path=?)", (path,))
            db.execute("DELETE FROM chunks WHERE path=?", (path,))


def add(db, path, source, regions):
    if not path.endswith(SEARCHABLE) or not active(db):
        return
    # Shared service configuration often includes application credentials.
    from depvoyage.extractors import cloud_context, handler

    if path.endswith((".yml", ".yaml", ".properties")) and handler(path) is cloud_context:
        return
    source = redact(path, source)
    indexed = trigrams(db)
    lines = source.split("\n")
    aligned = db.execute(
        "SELECT 1 FROM metadata WHERE key='extractors' AND instr(value, ':region1:')"
    ).fetchone()
    boundaries = {0, len(lines)}
    if aligned:
        boundaries.update(start - 1 for start, _, _, name in regions if name and 1 <= start <= len(lines))
    bounds = sorted(boundaries)
    offsets = [i for left, right in zip(bounds, bounds[1:]) for i in range(left, right, SIZE)]
    headers = {}
    for start, end, _, name in regions:
        if name:
            signature = lines[start - 1].strip()[:120]
            for i in range(bisect_right(offsets, start - 1) - 1, bisect_right(offsets, end - 1)):
                headers.setdefault(offsets[i], []).append(name + " " + signature)
    for offset, stop in zip(offsets, offsets[1:] + [len(lines)]):
        header = path + " " + " ".join(headers.get(offset, []))[:256]
        body = "\n".join(lines[offset:stop])
        store(db, path, offset + 1, header, body, indexed)


def store(db, path, start, header, body, indexed):
    key = db.execute("INSERT INTO chunks(path,start) VALUES(?,?)", (path, start)).lastrowid
    db.execute("INSERT INTO code_search(rowid,header,body) VALUES(?,?,?)", (key, header, body))
    if indexed:
        db.execute("INSERT INTO code_trigrams(rowid,header,body) VALUES(?,?,?)", (key, header, body))


def embed(db):
    while True:
        batch = db.execute("""SELECT id,header,body FROM chunks JOIN code_search ON code_search.rowid=id
                              WHERE vector IS NULL LIMIT 64""").fetchall()
        if not batch:
            break
        vectors = semantic.encode([h + "\n" + b[:2048] for _, h, b in batch])
        db.executemany(
            "UPDATE chunks SET vector=? WHERE id=?", ((v.tobytes(), r[0]) for v, r in zip(vectors, batch))
        )


def revision(db, path):
    row = db.execute(
        "SELECT head FROM revisions WHERE prefix IN ('',?)", (path.partition("/")[0] + "/",)
    ).fetchone()
    return row[0] if row else None


def file_at(db, path, revision_id, line=1, count=16):
    """Require the file digest or the exact indexed commit. No filesystem fallback."""
    row = db.execute("SELECT digest FROM files WHERE path=?", (path,)).fetchone()
    if not active(db) or not row or revision_id not in (row[0], revision(db, path)):
        raise ValueError("Source unavailable at this revision. Check index --code and index_status.")
    rows = db.execute(
        """SELECT start,body FROM chunks JOIN code_search ON code_search.rowid=id
                         WHERE path=? AND start BETWEEN ? AND ? ORDER BY start""",
        (path, line - SIZE + 1, line + count - 1),
    )
    lines = [
        s for start, body in rows for i, s in enumerate(body.split("\n"), start) if line <= i < line + count
    ]
    if not lines:
        raise ValueError("Source range unavailable")
    return {
        "path": path,
        "line": line,
        "digest": row[0],
        "commit": revision(db, path),
        "untrusted_lines": [s[:400] for s in lines],
        "clipped": any(len(s) > 400 for s in lines),
    }


def scoped_rank(db, match, terms):
    """Recompute FTS statistics only on authorized text. Bound private index size."""
    with closing(sqlite3.connect(":memory:")) as local:
        local.execute("PRAGMA temp_store=MEMORY")
        local.execute(
            "CREATE VIRTUAL TABLE visible USING fts5(header,body,path UNINDEXED,start UNINDEXED,digest UNINDEXED)"
        )
        size = 0
        for row in db.execute("""SELECT header,body,path,start,digest FROM chunks
            JOIN code_search ON id=code_search.rowid JOIN files USING(path)"""):
            size += len(row[0]) + len(row[1]) + len(row[2]) + 128
            if size > 8000000:
                break
            local.execute("INSERT INTO visible VALUES(?,?,?,?,?)", row)
        else:
            return list(
                local.execute(
                    """SELECT path,start,digest,body FROM visible
            WHERE visible MATCH ? ORDER BY rank,path,start LIMIT 501""",
                    (match,),
                )
            ), "scoped_bm25"
    rows = db.execute(
        """SELECT path,start,digest,body FROM code_search
            JOIN chunks ON code_search.rowid=id JOIN files USING(path)
            WHERE code_search MATCH ? ORDER BY path,start""",
        (match,),
    )
    return heapq.nsmallest(
        501, rows, key=lambda r: -sum(t in (r[0] + " " + r[3]).lower() for t in terms)
    ), "scoped_overlap"


def search_code(db, query, strategy="bm25", limit=5):
    if not active(db):
        raise ValueError("Source search disabled. Index with --code first.")
    if strategy == "auto":
        # Keep code-shaped lookups cheap and exact. A plain word may need case folding.
        term = query.strip()
        if not re.search(r"\s", term):
            result = search_code(db, term, "literal", limit)
            if result["matches"] or re.search(r"[^\w]", term):
                return result
        elif db.execute("SELECT 1 FROM chunks WHERE vector IS NOT NULL LIMIT 1").fetchone():
            try:
                return search_code(db, query, "rerank", limit)
            except semantic.Unavailable:
                return dict(search_code(db, query, "bm25", limit), fallback="semantic_unavailable")
        strategy = "bm25"
    hits = {}
    truncated = False
    scoped = False
    if strategy in ("bm25", "hybrid", "rerank"):
        terms = list(dict.fromkeys(re.findall(r"[^\W_]+", query.lower())))[:24]
        if not terms:
            raise ValueError("Include searchable words")
        match = " OR ".join('"' + t + '"' for t in terms)
        # Global BM25 statistics can reveal denied documents. Rank restricted hits locally.
        scoped = db.execute("SELECT 1 FROM sqlite_temp_master WHERE name='permitted'").fetchone()
        if scoped:
            rows, scoped_strategy = scoped_rank(db, match, terms)
        else:
            rows = list(
                db.execute(
                    """SELECT path,start,digest,body FROM code_search
                JOIN chunks ON code_search.rowid=id JOIN files USING(path)
                WHERE code_search MATCH ? ORDER BY rank,path,start LIMIT 501""",
                    (match,),
                )
            )
        truncated = len(rows) > 500
        rows = rows[:500]
        for rank, (path, start, digest, body) in enumerate(rows):
            line = next(
                (i for i, s in enumerate(body.split("\n"), start) if any(t in s.lower() for t in terms)),
                start,
            )
            hits[path, start, digest] = (1 / (60 + rank), line)
    if strategy in ("literal", "regex"):

        def test(s):
            return query in s

        if strategy == "regex":
            try:
                import re2

                options = re2.Options()
                options.log_errors = False
                test = re2.compile(query, options=options).search
            except ImportError as exc:
                raise ValueError("Install google-re2 for bounded regular expressions") from exc
            except re2.error as exc:
                raise ValueError("Invalid RE2 pattern") from exc
        # Only prefilter patterns whose mandatory literal is unambiguous.
        literal = query if strategy == "literal" else ""
        if strategy == "regex" and re.fullmatch(r"\^?[\w /-]+(?:\.\*[\w /-]+)*\$?", query):
            literal = max(query.strip("^$").split(".*"), key=len)
        sql = """SELECT path,start,digest,body FROM chunks JOIN files USING(path)
               JOIN code_search ON code_search.rowid=id"""
        params = ()
        if len(literal) >= 3 and "\0" not in literal and trigrams(db):
            sql += " WHERE id IN (SELECT rowid FROM code_trigrams WHERE code_trigrams MATCH ?)"
            params = ('"' + literal.replace('"', '""') + '"',)
        for path, start, digest, body in db.execute(sql + " ORDER BY path,start", params):
            line = next((i for i, s in enumerate(body.split("\n"), start) if test(s)), None)
            if line or test(path):
                hits[path, start, digest] = (1, line or start)
                if len(hits) > limit:
                    break
    if strategy in ("semantic", "hybrid", "rerank"):
        vector = semantic.encode([query])[0]
        rows = db.execute("""SELECT path,start,digest,vector FROM chunks JOIN files USING(path)
                           WHERE vector IS NOT NULL""")
        best = heapq.nlargest(501, semantic.scored(rows, vector))
        if not best:
            raise ValueError("Index with --code --semantic first")
        truncated |= len(best) > 500
        for rank, (score, key) in enumerate(best[:500]):
            if score >= 0.25:
                weight, line = hits.get(key, (0, key[1]))
                hits[key] = (weight + 1 / (60 + rank), line)
    ranked = sorted(hits, key=lambda k: (-hits[k][0], k))
    if strategy == "rerank":
        # Rerank only the authorized hybrid shortlist. Preserve semantic order for ties.
        def priority(key):
            path, start, _ = key
            header, body = db.execute(
                """SELECT header,body FROM chunks JOIN code_search ON code_search.rowid=id
                                    WHERE path=? AND start=?""",
                (path, start),
            ).fetchone()
            text = (header + "\n" + body).lower()
            phrase = query.lower() in text
            coverage = sum(word in text for word in terms) / len(terms)
            return hits[key][0] + 0.02 * phrase + 0.01 * coverage

        ranked[:50] = sorted(ranked[:50], key=priority, reverse=True)
    return {
        "strategy": {"bm25": scoped_strategy, "hybrid": "scoped_hybrid", "rerank": "scoped_rerank"}.get(
            strategy, strategy
        )
        if scoped
        else strategy,
        **({"lexical_strategy": scoped_strategy} if scoped else {}),
        "matches": [
            {"path": p, "line": hits[p, s, d][1], "start": s, "digest": d, "commit": revision(db, p)}
            for p, s, d in ranked[:limit]
        ],
        "truncated": truncated or len(hits) > limit,
    }


def symbol_nodes(db, path, start, end, symbol):
    nodes = db.execute(
        """SELECT DISTINCT node FROM (
           SELECT src AS node FROM edges WHERE path=? AND line BETWEEN ? AND ?
           UNION SELECT node FROM bindings WHERE path=? AND line BETWEEN ? AND ? AND role='definition'
        ) WHERE substr(node,-length(?))=? AND instr(node,?)>0 ORDER BY node LIMIT 6""",
        (path, start, end, path, start, end, "." + symbol, "." + symbol, path + "."),
    )
    return [n for (n,) in nodes]


def find_symbol(db, symbol, limit=10):
    if member := re.fullmatch(r"([\w$]+)[.#]([\w$]+)(?:\(\))?", symbol):
        owner, symbol = member.groups()
        rows = db.execute(
            """SELECT DISTINCT path,start,end,kind,digest FROM regions r JOIN files USING(path)
            WHERE name=? AND kind IN ('function','method') AND ?=(
                SELECT CASE WHEN count(DISTINCT c.name)=1 THEN min(c.name) END
                FROM regions c WHERE c.path=r.path AND c.kind='class' AND c.start<=r.start AND c.end>=r.end
                GROUP BY c.start,c.end ORDER BY c.start DESC,c.end LIMIT 1)
            ORDER BY path,start,end LIMIT ?""",
            (symbol, owner, limit + 1),
        ).fetchall()
    else:
        rows = db.execute(
            """SELECT DISTINCT path,start,end,kind,digest FROM regions JOIN files USING(path)
                             WHERE name=? ORDER BY path,start LIMIT ?""",
            (symbol, limit + 1),
        ).fetchall()
    matches = []
    for path, start, end, kind, digest in rows[:limit]:
        # A name alone cannot distinguish two declarations in the same file.
        matches.append(
            {
                "path": path,
                "line": start,
                "end": end,
                "kind": kind,
                "digest": digest,
                "commit": revision(db, path),
                "candidates": symbol_nodes(db, path, start, end, symbol),
                "global_definitions": [
                    key
                    for (key,) in db.execute(
                        """SELECT DISTINCT symbol FROM occurrences
                     JOIN revisions USING(prefix,head) JOIN files USING(path)
                     WHERE path=? AND line BETWEEN ? AND ? AND role='definition'
                     AND instr(symbol,?)>0 ORDER BY symbol LIMIT 6""",
                        (path, start, end, symbol),
                    )
                ],
            }
        )
    return {"matches": matches, "truncated": len(rows) > limit}


def references(db, node, kind="all", mode="native"):
    from depvoyage.planning import explore

    # References have a fixed radius. Only a cap inside that radius is truncation.
    result = explore(db, [node], mode, 1, "both", check_boundary=False)
    if node.startswith("topic:") and (mode.startswith("native") or mode == "combined"):
        configured_topics(db, node, result)

    def include(edge):
        rel = edge["relation"]
        if kind == "callers":
            return edge["target"] == node and (
                rel.startswith("calls")
                or rel
                in {
                    "contract_exact",
                    "contract_manual",
                    "grpc_calls",
                    "webclient_calls",
                    "feign_calls",
                    "java_calls",
                    "ts_calls",
                    "go_calls",
                    "py_calls",
                }
            )
        if kind == "implementations":
            return (
                edge["source"] == node
                and rel
                in {
                    "implemented_by",
                    "scip_implemented_by",
                    "handles",
                    "spring_handler",
                    "grpc_handler",
                    "grpc_go_handler",
                    "go_http_handler",
                }
                or edge["target"] == node
                and rel in ("implements", "java_overrides")
            )
        if kind == "consumers":
            return (
                edge["target"] == node
                and (
                    rel.startswith("calls")
                    or rel
                    in {
                        "uses",
                        "uses_symbol",
                        "scip_references",
                        "contract_exact",
                        "contract_manual",
                        "feign_calls",
                        "webclient_calls",
                        "http_client",
                        "accepts_body",
                        "grpc_calls",
                    }
                )
            ) or (edge["source"] == node and rel in SUBSCRIBERS)
        return True

    selected = [e for e in result["relationships"] if include(e)]
    evidence = []
    for edge in selected:
        refs = [result["evidence"][i] for i in edge["citations"]]
        edge["citations"] = list(range(len(evidence), len(evidence) + len(refs)))
        evidence.extend(refs)
    return {"relationships": selected, "evidence": evidence, "truncated": result["truncated"], "mode": mode}


def visible_topic(db, key):
    """Use a single visible topic setting. Keep the setting itself as a second citation."""
    rows = db.execute(
        """SELECT DISTINCT dst,path,line,digest FROM edges JOIN files USING(path)
        WHERE src=? AND rel='resolves_to' ORDER BY path,line LIMIT 2""",
        (key,),
    ).fetchall()
    if len(rows) == 1 and rows[0][0].startswith("topic:"):
        target, path, line, digest = rows[0]
        return target, [dict(path=path, line=line, digest=digest)]
    return None


def configured_topics(db, node, result):
    """Project a configured endpoint for direct lookups without changing graph paths."""
    from depvoyage import graph

    revisions = {}
    keys = {
        f["source"]
        for f in result["evidence"]
        if f["provider"] == "native" and f["relation"] == "resolves_to" and f["target"] == node
    }
    for key in sorted(keys):
        setting = visible_topic(db, key)
        if not setting or setting[0] != node:
            continue
        for row in db.execute(
            """SELECT src,rel,dst,path,line,digest FROM edges JOIN files USING(path)
               WHERE dst=? AND rel IN ('publishes','consumes') ORDER BY path,line,src,rel LIMIT 101""",
            (key,),
        ):
            if len(result["evidence"]) >= 100 or len(result["relationships"]) >= 60:
                result["truncated"] = True
                return
            src, dst = (node, row[0]) if row[1] == "consumes" else (row[0], node)
            result["relationships"].append(
                dict(source=src, target=dst, relation=row[1], citations=[len(result["evidence"])], depth=1)
            )
            result["evidence"].append(
                dict(
                    graph.fact(db, row, revisions),
                    provider="native",
                    resolved_target=node,
                    configuration=setting[1],
                )
            )


def interface(target, ref):
    if target.startswith("service-http:"):
        method, _, route = target[13:].partition(" ")
        return "http:" + route, method
    if target.startswith("url:"):
        url = urlsplit(target[4:])
        method = ref.get("method")
        if ref["relation"].startswith("calls_") and ref["relation"] != "calls_http":
            method = ref["relation"][6:].upper()
        return "http:" + url.netloc + re.sub(r"\{[^/{}]*\}", "{}", url.path), method
    return target, None


def merge_routes(pairs):
    """Only match one visible whole-segment template with identical caller, host and verb."""
    for key, item in list(pairs.items()):
        caller, url, verb, _ = key
        if not verb or not url.startswith("http:") or item["signals"] != ["observed"] or "{" in url:
            continue
        parts = url.split("/")
        matches = []
        for (src, route, method, _), candidate in pairs.items():
            if (
                src != caller
                or method != verb
                or "{}" not in route
                or not ({"static", "declared"} & set(candidate["signals"]))
            ):
                continue
            pattern = route.split("/")
            if (
                len(parts) == len(pattern)
                and parts[0] == pattern[0]
                and all(a == b or (a == "{}" and b) for a, b in zip(pattern, parts))
            ):
                matches.append(candidate)
        if len(matches) != 1:
            continue
        match = matches[0]
        match["route_match"] = "unique_visible_template"
        for field in ("signals", "sources"):
            match[field] = sorted(set(match[field]) | set(item[field]))
        match["missing"] = [kind for kind in match["missing"] if kind != "observed"]
        match["citations"].extend(item["citations"])
        for env, stamp in item["last_seen"].items():
            previous = match["last_seen"].get(env)
            if not previous or datetime.fromisoformat(stamp.replace("Z", "+00:00")) > datetime.fromisoformat(
                previous.replace("Z", "+00:00")
            ):
                match["last_seen"][env] = stamp
        del pairs[key]
    return list(pairs.values())


def observation_window(pairs, environment, max_age_seconds, as_of):
    """Annotate latest visible evidence. Other environments never make a pair current."""
    if not environment or not max_age_seconds:
        raise ValueError("Provide both environment and max_age_seconds for observation freshness.")
    try:
        now = datetime.fromisoformat(as_of.replace("Z", "+00:00")) if as_of else datetime.now(timezone.utc)
        if now.utcoffset() is None:
            raise ValueError
        now = now.astimezone(timezone.utc)
    except (ValueError, OverflowError) as exc:
        raise ValueError("Use a time with a UTC offset for as_of.") from exc
    counts = dict(current=0, stale=0, future=0, unseen=0)
    for item in pairs:
        stamp = item["last_seen"].get(environment)
        age = (now - datetime.fromisoformat(stamp.replace("Z", "+00:00"))).total_seconds() if stamp else None
        if age is None:
            state = "unseen"
        elif age < 0:
            state = "future"
        elif age > max_age_seconds:
            state = "stale"
        else:
            state = "current"
        counts[state] += 1
        static = bool({"static", "declared"}.intersection(item["signals"]))
        if state == "future":
            action = "Check the source clock and timestamp."
        elif state == "unseen":
            action = "Check sampling, instrumentation and environment coverage."
        elif state == "stale":
            action = "Refresh observations before inferring current use."
        elif not static:
            action = "Inspect an observed dependency without a visible declaration or static link."
        else:
            action = "Verify method, caller identity and version against the cited sources."
        item["observation"] = dict(
            status=state,
            age_seconds=age,
            observed_at=stamp,
            observed_only=bool(stamp and not static),
            action=action,
        )
    return dict(
        environment=environment,
        max_age_seconds=max_age_seconds,
        as_of=now.isoformat(),
        counts=counts,
        scope="Latest visible observation per pair. Missing or stale telemetry cannot establish inactivity. Other environments remain visible. The reference time does not replay history.",
    )


def reconcile(db, node, mode="native", environment=None, max_age_seconds=None, as_of=None):
    from depvoyage.service_context import Identities

    result = references(db, node, mode=mode)
    identities = None
    if mode.startswith("native") or mode == "combined":
        if node.startswith("service:"):
            Identities(db).clients(db, node, result)
        elif node.startswith(("topic:", "table:")):
            identities = Identities(db)
    pairs = {}
    for e in result["relationships"]:
        for i in e["citations"]:
            ref = result["evidence"][i]
            src, dst = identities.endpoints(e, ref) if identities else (e["source"], e["target"])
            target, method = interface(dst, ref)
            operation = None
            if e["relation"] in TABLE_READS:
                operation = "read"
            elif e["relation"] in TABLE_WRITES:
                operation = "write"
            elif e["relation"] in SUBSCRIBERS and src.startswith("topic:"):
                operation = "consume"
            elif e["relation"] in PUBLISHERS and target.startswith("topic:"):
                operation = "publish"
            pair = (src, target, method, operation)
            item = pairs.setdefault(
                pair,
                {
                    "source": src,
                    "target": dst,
                    "interface": src if operation == "consume" else target,
                    "method": method,
                    "sources": set(),
                    "signals": set(),
                    "citations": [],
                    "last_seen": {},
                },
            )
            if operation:
                item["operation"] = operation
            item["sources"].add(ref["provider"])
            item["citations"].append(i)
            provenance = ref["provenance"]
            if e["relation"] in OBSERVATIONS:
                env = ref["environment"]
                stamp = ref["observed_at"]
                if env not in item["last_seen"] or datetime.fromisoformat(
                    stamp.replace("Z", "+00:00")
                ) > datetime.fromisoformat(item["last_seen"][env].replace("Z", "+00:00")):
                    item["last_seen"][env] = stamp
                signal = "observed"
            elif ref["path"].endswith(".depvoyage.jsonl") or provenance in ("contract", "declared"):
                signal = "declared"
            elif (
                provenance in ("static", "compiler")
                or e["relation"] in ("feign_calls", "webclient_calls", "http_client")
                or ref["provider"] != "native"
                and e["relation"] in ("calls", "handles", "consumes", "publishes", "calls_http")
            ):
                signal = "static"
            else:
                signal = "other"
            item["signals"].add(signal)
    for item in pairs.values():
        for key in ("signals", "sources"):
            item[key] = sorted(item[key])
        item["missing"] = sorted({"static", "declared", "observed"} - set(item["signals"]))
    report = {
        "pairs": merge_routes(pairs) if not result["truncated"] else list(pairs.values()),
        "evidence": result["evidence"],
        "truncated": result["truncated"],
        "mode": mode,
    }
    if any(v is not None for v in (environment, max_age_seconds, as_of)):
        report["window"] = observation_window(report["pairs"], environment, max_age_seconds, as_of)
    return report


def endpoint_key(node, relation):
    """An exact search key only. Service identities stay distinct in the graph."""
    kind, _, label = node.partition(":")
    try:
        if kind in ("route", "http", "service-http", "scoped-route"):
            verb, _, path = label.partition(" ")
            if kind == "scoped-route":
                path = path.rpartition(" ")[2]
            if kind == "service-http":
                path = "/" + path.partition("/")[2]
            elif kind == "http":
                path = urlsplit(path).path
        elif kind == "url" and relation.startswith("calls_"):
            verb = relation[6:].upper()
            path = urlsplit(label).path
        elif kind == "repowise" and relation == "calls_http":
            verb, _, path = label.rpartition(":http::")[2].partition("::")
        else:
            return None
    except ValueError:
        return None
    if not path.startswith("/") or verb not in ("GET", "POST", "PUT", "PATCH", "DELETE"):
        return None
    return "@route:" + verb + " " + re.sub(r"\{[^/{}]*\}", "{}", path.rstrip("/") or "/")


def review_neighbors(db, item):
    """Return bounded candidate head locations, including replacement handlers."""
    category = item["category"]
    if category in ("removed_route", "removed_operation"):
        node = item["target"] if category == "removed_route" else item["source"]
        key = endpoint_key(node, item["relation"])
        if not key:
            return None
        rows = db.execute(
            """SELECT e.path,e.line,e.src,e.rel,e.dst,f.digest
                FROM words w JOIN edges e ON e.path=w.path AND e.dst=w.node
                JOIN files f ON f.path=e.path WHERE w.term=? AND (e.rel=?
                OR e.rel IN ('webclient_calls','feign_calls','handles'))
                UNION SELECT e.path,e.line,e.src,e.rel,e.dst,f.digest
                FROM bindings b JOIN edges e ON e.path=b.path JOIN files f ON f.path=e.path
                WHERE b.symbol=? AND (
                    (b.role='spring_lookup' AND e.src=b.node AND e.rel='spring_handler')
                 OR (b.role='spring_url_lookup' AND e.dst=b.node AND e.rel='http_client' AND e.line=b.line))
                ORDER BY 1,2,3,4,5 LIMIT 51""",
            (key, "calls_" + key.removeprefix("@route:").partition(" ")[0].lower(), key),
        ).fetchall()
        candidates = [
            row
            for row in rows
            if endpoint_key(row[2] if row[3] == "spring_handler" else row[4], row[3]) == key
        ]
        limited = len(rows) > 50
        scope = "Method and route candidates. Host and service identity need verification."
    elif category in ("removed_publisher", "removed_subscription") and item["target"].startswith("topic:"):
        candidates = db.execute(
            """SELECT path,line,src,rel,dst,digest FROM edges JOIN files USING(path)
              WHERE rel IN ('consumes','publishes') AND (dst=? OR dst IN (
                SELECT src FROM edges WHERE rel='resolves_to' AND src IN (
                  SELECT src FROM edges WHERE rel='resolves_to' AND dst=?)
                GROUP BY src HAVING count(*)=1))
              ORDER BY path,line,src LIMIT 9""",
            (item["target"], item["target"]),
        ).fetchall()
        limited = len(candidates) > 8
        scope = "Exact topic candidates. Check cluster and environment."
    else:
        return None
    return {
        "scope": scope,
        "truncated": limited or len(candidates) > 8,
        "locations": [
            {"path": path, "line": line, "source": src, "relation": rel, "target": dst, "digest": digest}
            for path, line, src, rel, dst, digest in candidates[:8]
        ],
    }


def locate_code(db, query, mode="native", limit=8, kind="all", task="coding"):
    """Find structured references before considering ranked text."""
    if kind == "functions":
        from depvoyage import locations

        anchors = locate_files(
            db, query, mode, 25, "all", "auto" if task == "coding" else task, keep_lines=True
        )
        return locations.functions(db, query, anchors, limit)
    return locate_files(db, query, mode, limit, kind, task)


def locate_files(db, query, mode, limit, kind, task, *, keep_lines=False):
    from depvoyage import locations, providers
    from depvoyage.graph import terms
    from depvoyage.planning import MODES, explore, explore_dependencies

    endpoint = re.search(r"\b(GET|POST|PUT|DELETE|PATCH)\s+(/[^\s,;?`)]+|/)", query, re.IGNORECASE)
    topic = re.search(r"\btopic:[\w.-]+(?:/[\w.-]+)?(?![\w./-])", query)
    exact = query.startswith(("scip:", "scip-file:", "service:", "route:", "service-http:", "url:", "table:"))
    if task == "auto" and kind == "all" and topic:
        consumer = re.search(
            r"\b(?:consumer[s]?|consumes?|subscribers?|subscribes?)\b", query[: topic.start()], re.I
        )
        producer = re.search(
            r"\b(?:producers?|produces?|publishers?|publish(?:es)?)\b", query[: topic.start()], re.I
        )
        if bool(consumer) != bool(producer):
            kind = "consumers" if consumer else "publishers"
    if task == "review" and kind == "all" and (endpoint or topic or query.startswith("scip:")):
        kind = "consumers"
    native = mode == "combined" or mode.startswith("native")
    service = task in ("auto", "incident") and query.startswith("service:") and kind == "all"
    if task == "auto" and not (endpoint or topic or exact) and kind == "all" and native:
        if direct := locations.direct(db, query, limit):
            return dict(direct, mode=mode, next_tool="file_at" if active(db) else "list_symbols")
        if re.search(r"\b(?:topic|symbol):", query):
            return dict(
                strategy="one_hop",
                mode=mode,
                matches=[],
                truncated=False,
                scope="Check the exact identifier.",
            )
    if service and task == "incident":
        # Existing incident clients consume individual facts, including the observation time and row.
        report = reconcile(db, query, mode)
        return {
            "strategy": "reconcile",
            "matches": report["evidence"][:limit],
            "truncated": report["truncated"] or len(report["evidence"]) > limit,
            "hint": query,
            "mode": mode,
            "next_tool": "reconcile",
        }
    if service and not endpoint:
        hint = query
        result = reconcile(db, query, mode)
    elif endpoint:
        hint = endpoint[1].upper() + " " + (endpoint[2].rstrip(".:!\"'/") or "/")
        key = endpoint_key("route:" + hint, "handles")
        seeds = []
        if native:
            seeds = [
                node
                for (node,) in db.execute(
                    """SELECT node FROM words WHERE term=?
                    UNION SELECT node FROM bindings WHERE role IN ('spring_lookup','spring_url_lookup') AND symbol=?
                    ORDER BY node LIMIT 26""",
                    (key, key),
                )
            ]
        extra = providers.search(db, [key], MODES[mode])
        seeds = list(dict.fromkeys(seeds + extra))
        result = explore(db, seeds[:25], mode, 1, "both", check_boundary=False)
        result["truncated"] |= len(seeds) > 25 or len(extra) >= 6
    elif topic or exact:
        hint = topic[0].rstrip(".") if topic else query
        result = explore(db, [hint], mode, 1, "both", check_boundary=False)
        if topic and native:
            configured_topics(db, hint, result)
    else:
        hint = query
        if task == "auto" and native and kind == "all" and active(db) and not re.search(r"\s", query.strip()):
            return dict(search_code(db, query, "auto", limit), mode=mode, hint=hint, next_tool="file_at")
        result = (
            explore_dependencies(db, hint, mode=mode, depth=1, check_boundary=False)
            if terms(hint)
            else {"evidence": [], "truncated": False}
        )

    def relevant(edge):
        rel = edge["relation"]
        if kind == "implementations" and rel not in (
            "handles",
            "spring_handler",
            "http_handler",
            "implements",
            "implemented_by",
            "java_overrides",
            "scip_implemented_by",
            "defines_operation",
        ):
            return False
        if kind == "consumers" and not (
            rel.startswith("calls")
            or rel in SUBSCRIBERS
            or rel
            in (
                "feign_calls",
                "http_client",
                "webclient_calls",
                "uses",
                "grpc_calls",
                "accepts_body",
                "scip_references",
                "scip_calls",
            )
        ):
            return False
        if kind == "consumers" and hint.startswith("scip:") and edge["target"] != hint:
            return False
        if kind == "publishers" and rel not in PUBLISHERS:
            return False
        if not endpoint:
            return True
        return any(endpoint_key(edge[side], edge["relation"]) == key for side in ("source", "target"))

    # Keep one primary pointer per file. An extra independent citation does not use up another slot.
    by_path = {}
    for edge in result["evidence"]:
        if relevant(edge):
            path = edge["path"]
            row = by_path.setdefault(
                path,
                {
                    "path": path,
                    "line": edge["line"],
                    "digest": edge["digest"],
                    "commit": revision(db, path),
                    "sources": [],
                    "evidence": [],
                },
            )
            if keep_lines:
                row.setdefault("lines", set()).add(edge["line"])
            if edge["provider"] not in row["sources"]:
                row["sources"].append(edge["provider"])
                row["evidence"].append(
                    {
                        k: edge[k]
                        for k in (
                            "line",
                            "relation",
                            "source",
                            "target",
                            "key",
                            "configuration",
                            "resolved_target",
                            "service_site",
                            "argument_line",
                            "default_line",
                            "conditional",
                            "provenance",
                            "environment",
                            "observed_at",
                        )
                        if k in edge
                    }
                )
    if kind == "all" and not (endpoint or topic or exact) and active(db) and native:
        if task == "auto":
            combined = locations.rank(db, query, by_path, limit)
            combined["truncated"] |= result["truncated"]
            return dict(combined, mode=mode, hint=hint, next_tool="file_at")
        if not by_path:
            strategy = "bm25"
            if (
                task == "discovery"
                and db.execute("SELECT 1 FROM chunks WHERE vector IS NOT NULL LIMIT 1").fetchone()
            ):
                strategy = "rerank"
            fallback = search_code(db, query, strategy=strategy, limit=limit)
            return {**fallback, "mode": mode, "hint": hint}
    gaps = []
    if endpoint and not result["truncated"] and kind in ("all", "implementations"):
        if not any(
            e["relation"] in ("handles", "spring_handler", "http_handler") and relevant(e)
            for e in result["evidence"]
        ):
            gaps.append("no_visible_handler")
    return {
        "strategy": "reconcile" if service and not endpoint else "one_hop",
        **({"gaps": gaps} if gaps else {}),
        "next_tool": {
            "auto": "file_at" if active(db) else "expand_node",
            "coding": "file_at",
            "review": "references",
            "incident": "reconcile",
            "discovery": "file_at",
        }[task],
        "hint": hint,
        "mode": mode,
        "matches": list(by_path.values())[:limit],
        "truncated": len(by_path) > limit or result["truncated"],
        "scope": "Candidate locations only. Matching paths may span unrelated services. Check host and revision.",
    }
