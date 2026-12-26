"""Narrow stack frames and source locations to indexed, visible paths."""

import re
from pathlib import PurePosixPath

from depvoyage import context, test_selection


PYTHON_FRAME = re.compile(r"""File ["']([^"'\r\n]+)["'], line (\d+)""")
JVM_FRAME = re.compile(r"\bat\s+(?:[\w.@-]+/)?([\w.$]+)\.([\w$<>]+)\(([^()/:\s]+):(\d+)\)")
LOCATION = re.compile(r"([\w.$/\\-]+\.[\w]+)(?::(\d+)(?::\d+)?)?")
COMMON = frozenset(
    "the and with from this that for how are was does can could where what which when into have use via why".split()
)


def keywords(query):
    """Match intact identifiers as well as their component words."""
    words = {}
    for name in re.findall(r"[^\W_]+", query):
        for word in (name, *re.split(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", name)):
            word = word.lower()
            if len(word) >= 3 and word not in COMMON and not word.isnumeric():
                words[word] = None
                if len(word) > 4 and word.endswith("s") and not word.endswith("ss"):
                    words[word[:-1]] = None
    return list(words)[:24]


def parse(query):
    """Use only the first complete frame. Never open a client-supplied path."""
    if match := PYTHON_FRAME.search(query):
        return match[1], int(match[2])
    if match := JVM_FRAME.search(query):
        package = match[1].rpartition(".")[0].replace(".", "/")
        return (package + "/" if package else "") + match[3], int(match[4])
    if match := LOCATION.fullmatch(query.strip().strip("`")):
        if match[2] or match[1].endswith(context.SEARCHABLE):
            return match[1], int(match[2]) if match[2] else None
    return None


def locate(db, location, limit):
    path, line = location
    path = path.replace("\\", "/").removeprefix("./")
    result = {
        "strategy": "source_location",
        "matches": [],
        "truncated": False,
        "scope": "Indexed paths only. Verify the revision and any ambiguous suffix before using a frame.",
    }
    if ".." in path.split("/") or (line is not None and not 1 <= line <= 100000000):
        return result
    # An absolute build path is useful only through a matching indexed suffix.
    # A relative path must match every supplied component, even for denied files.
    if path.startswith("/") or re.match(r"^[a-zA-Z]:/", path):
        rows = db.execute(
            """SELECT path,digest FROM files WHERE substr(?, -length(path)-1)='/'||path
               ORDER BY length(path) DESC,path LIMIT ?""",
            (path, limit + 1),
        ).fetchall()
    else:
        rows = db.execute("SELECT path,digest FROM files WHERE path=?", (path,)).fetchall()
        if not rows:
            rows = db.execute(
                """SELECT path,digest FROM files WHERE substr(path,-length(?)-1)='/'||?
                   ORDER BY path LIMIT ?""",
                (path, path, limit + 1),
            ).fetchall()
    retained = context.active(db)
    result.update(truncated=len(rows) > limit, ambiguous=len(rows) > 1)
    for name, digest in rows[:limit]:
        if line is not None:
            if retained:
                try:
                    context.file_at(db, name, digest, line, 1)
                except ValueError:
                    continue
            elif not db.execute("SELECT 1 FROM excerpts WHERE path=? AND line=?", (name, line)).fetchone():
                continue
        result["matches"].append(
            dict(path=name, digest=digest, line=line or 1, commit=context.revision(db, name))
        )
    return result


def direct(db, query, limit):
    """Route explicit locations before spending a search budget on related words."""
    if location := parse(query):
        return locate(db, location, limit)
    if match := re.fullmatch(r"(symbol:)?([\w$]+(?:[.#][\w$]+)?)(?:\(\))?", query.strip().strip("`")):
        found = context.find_symbol(db, match[2], limit)
        if found["matches"] or match[1] or "#" in match[2]:
            return dict(found, strategy="symbol", hint=match[2])
    return None


def enclosing(db, path, lines):
    # There are at most 100 evidence lines. Bind each line, including noncontiguous hits.
    condition = " OR ".join("? BETWEEN start AND end" for _ in lines)
    return db.execute(
        f"""SELECT start,end,name,kind FROM regions WHERE path=? AND kind IN ('function','method')
        AND name!='' AND ({condition}) ORDER BY end-start,start,name LIMIT 201""",
        (path, *sorted(lines)),
    ).fetchall()


def method_terms(text):
    return {
        word[:-1] if len(word) > 3 and word.endswith("s") and not word.endswith("ss") else word
        for word in keywords(text)
    }


def body_matches(db, path, words):
    """Inspect a bounded window of authorized retained code. Never return a body."""
    if len(words) < 2:
        return {}, False
    rows = db.execute(
        """SELECT start,substr(body,1,4097) FROM chunks JOIN code_search ON code_search.rowid=id
        WHERE path=? ORDER BY start LIMIT 65""",
        (path,),
    ).fetchall()
    limited = len(rows) > 64
    matches = {}
    for first, body in rows[:64]:
        limited |= len(body) > 4096
        for line, text in enumerate(body[:4096].split("\n"), first):
            lower = text.lower()
            if any(word in lower for word in words):
                terms = words.intersection(method_terms(text))
                if terms:
                    matches[line] = terms
    return matches, limited


def members(db, hit):
    """List direct members only, excluding nested classes and inner functions."""
    return db.execute(
        """SELECT start,end,name,kind FROM regions r WHERE path=? AND start>=? AND end<=?
        AND kind IN ('function','method') AND name!='' AND NOT EXISTS (
            SELECT 1 FROM regions parent WHERE parent.path=r.path AND parent.kind IN ('class','method','function')
            AND parent.start>=? AND parent.end<=? AND (parent.start>? OR parent.end<?)
            AND parent.start<=r.start AND parent.end>=r.end
            AND (parent.start<r.start OR parent.end>r.end OR parent.kind='class'))
        ORDER BY start,end,name LIMIT 201""",
        (hit["path"], hit["line"], hit["end"], hit["line"], hit["end"], hit["line"], hit["end"]),
    ).fetchall()


def functions(db, query, anchors, limit):
    """Keep separate locations within one file, prioritizing the enclosing declaration."""
    matches = {}
    words = method_terms(query) - {"get", "set", "new", "fix", "add", "test", "run", "service"}
    expected = re.split(r"[.#]", anchors["hint"])[-1] if anchors["strategy"] == "symbol" else None
    entire_file = anchors["strategy"] == "source_location" and parse(query)[1] is None
    classes = set(re.findall(r"\b[A-Z][a-z0-9]+[A-Z][\w$]*\b", query))
    truncated = anchors["truncated"]
    for index, hit in enumerate(anchors["matches"]):
        path = hit["path"]
        lines = hit.get("lines", {hit["line"]})
        prose = "start" in hit
        member = expected and hit.get("kind") == "class"
        bodies = {}
        owners = []
        if member:
            rows = members(db, hit)
        elif prose or entire_file:
            rows = db.execute(
                """SELECT start,end,name,kind FROM regions WHERE path=? AND kind IN ('function','method')
                AND name!='' ORDER BY start,end,name LIMIT 201""",
                (path,),
            ).fetchall()
            if len(rows) > 200 and prose:
                truncated = True
                rows = enclosing(db, path, lines)
            elif rows and prose:
                bodies, limited = body_matches(db, path, words)
                truncated |= limited
                if classes:
                    owners = db.execute(
                        "SELECT start,end,name FROM regions WHERE path=? AND kind='class' ORDER BY start DESC,end LIMIT 201",
                        (path,),
                    ).fetchall()
                    truncated |= len(owners) > 200
        else:
            rows = enclosing(db, path, lines)
        truncated |= len(rows) > 200
        for start, end, name, kind in rows[:200]:
            if expected and not member and (name != expected or start != hit["line"]):
                continue
            covered = (
                None if entire_file or member else min((n for n in lines if start <= n <= end), default=None)
            )
            overlap = words.intersection(method_terms(name)) if prose else set()
            owner = (
                expected if member else next((c for lo, hi, c in owners if lo <= start and hi >= end), None)
            )
            if not member and owner not in classes:
                owner = None
            terms = set()
            for n, found in bodies.items():
                if start <= n <= end:
                    terms.update(found)
            if not entire_file and covered is None and not overlap and not owner and len(terms) < 2:
                continue
            # Several matching terms outweigh a single generic occurrence in a higher-ranked file.
            weight = 1 + int(covered is not None) + len(overlap) ** 2 + len(terms - overlap)
            if owner:
                weight += 5
            if prose and name.lower() in words:
                weight += 2
            elif prose and name in ("equals", "hashCode", "toString", "__str__", "__eq__", "__repr__"):
                # Generated equality and formatting routines often repeat every field in a class.
                weight *= 0.4
            score = weight / (15 + index)
            row = dict(
                path=path,
                digest=hit["digest"],
                commit=hit.get("commit"),
                line=start,
                end=end,
                symbol=name,
                kind=kind,
            )
            if covered is not None:
                row["matched_line"] = covered
            if owner:
                row["matched_class"] = owner
            if overlap or terms:
                row["matched_terms"] = sorted(overlap | terms)
            key = (path, start, end, name)
            if key not in matches or score > matches[key][0]:
                matches[key] = (score, row)
    ranked = sorted(matches.values(), key=lambda v: (-v[0], v[1]["path"], v[1]["line"], v[1]["end"]))
    return dict(
        strategy="functions",
        retrieval_strategy=anchors["strategy"],
        mode=anchors["mode"],
        matches=[row for _, row in ranked[:limit]],
        truncated=truncated or len(ranked) > limit,
        next_tool="file_at" if context.active(db) else "list_symbols",
        scope="Named regions in the first 25 visible results. Check overloads and revision before editing.",
        **({"fallback": anchors["fallback"]} if "fallback" in anchors else {}),
        **({"gaps": anchors["gaps"]} if "gaps" in anchors else {}),
    )


def focus(db, hit, words):
    """Anchor a candidate at a uniquely matching declaration within the same file."""
    path = hit["path"]
    if not path.endswith(context.SUFFIXES):
        return
    methods = db.execute(
        """SELECT start,end,name FROM regions WHERE path=? AND kind IN ('function','method')
           AND name!='' ORDER BY start,end LIMIT 201""",
        (path,),
    ).fetchall()
    if not methods or len(methods) > 200:
        return
    terms = words.difference(
        keywords(PurePosixPath(path).stem), {"get", "set", "add", "fix", "new", "test", "run", "service"}
    )
    if not terms:
        return
    choices = []
    for start, end, name in methods:
        overlap = terms.intersection(keywords(name))
        if overlap:
            choices.append(((name.lower() in terms, len(overlap)), start, end, name))
    if not choices:
        return
    choices.sort(reverse=True)
    if len(choices) > 1 and choices[0][0] == choices[1][0]:
        return
    _, start, end, name = choices[0]
    if not start <= hit["line"] <= end:
        chunk = db.execute(
            "SELECT max(start) FROM chunks WHERE path=? AND start<=?", (path, start)
        ).fetchone()[0]
        if not chunk:
            return
        hit.update(start=chunk, line=start)
    hit["symbol"] = name


def rank(db, query, candidates, limit):
    """Rank prose by source and path, attaching any corroborating graph evidence."""
    text = context.search_code(db, query, "auto", limit=100)
    words = set(keywords(query))
    tests = bool(words & {"test", "spec", "fixture", "testing"})
    config = bool(words & {"yaml", "config", "manifest", "pom", "properties", "schema", "sql", "deployment"})
    scores = {}
    rows = {}
    for hit in text["matches"]:
        path = hit["path"]
        if path not in rows:
            scores[path] = 1 / (30 + len(rows))
            rows[path] = hit
    for path in rows:
        if path in candidates:
            rows[path].update(sources=candidates[path]["sources"], evidence=candidates[path]["evidence"])
        stem = PurePosixPath(path).stem
        if stem.lower() in words:
            scores[path] += 0.04
        elif words.intersection(keywords(stem)):
            scores[path] += 0.01
        if test_selection.exclude_from_package(path):
            scores[path] *= 1.8 if tests else 0.5
        elif path.endswith(context.SUFFIXES):
            scores[path] *= 1.0 if config else 1.5
    ranked = sorted(rows, key=lambda p: -scores[p])
    for path in ranked[:limit]:
        focus(db, rows[path], words)
    if not ranked and candidates:
        return dict(
            strategy="one_hop", matches=list(candidates.values())[:limit], truncated=len(candidates) > limit
        )
    return dict(
        text,
        strategy="one_hop+" + text["strategy"] if rows.keys() & candidates.keys() else text["strategy"],
        matches=[rows[p] for p in ranked[:limit]],
        truncated=text["truncated"] or len(ranked) > limit,
    )
