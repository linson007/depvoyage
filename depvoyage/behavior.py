"""Conservative review hints from retained source and exported PR metadata."""

import json
import re
import subprocess
from collections import defaultdict

from depvoyage import compatibility, context, git_sources
from depvoyage.json_util import read_artifact, unique

# Match one simple comparison on a control-flow line. Do not include source in reports.
GUARD = re.compile(
    r"^\s*(?:else\s+)?(?:if|elif|while)\b\s*\(?\s*([\w.]+)\s*"
    r"(===|!==|==|!=|>=|<=|>|<)\s*([\w.]+)\s*\)?\s*[:{]?\s*$"
)

HUNK = re.compile(rb"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", re.MULTILINE)


def changed_ranges(base, head, root, item):
    """Locate both sides of a PR diff, including deletions and non-parent comparisons."""
    path = item["path"]
    prefix = path.partition("/")[0] + "/"
    versions = []
    for db, side in ((base, "base"), (head, "head")):
        row = db.execute("SELECT prefix,head FROM revisions WHERE prefix IN ('',?)", (prefix,)).fetchone()
        if not row or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", row[1]):
            return None
        if versions and row[0] != versions[0][0]:
            return None
        versions.append(row)
        if item[side + "_digest"] is not None:
            compatibility.blob(db, root, path, item[side + "_digest"])
        elif db.execute("SELECT 1 FROM files WHERE path=?", (path,)).fetchone():
            return None  # A parse failure is not an addition or deletion.
    prefix, before = versions[0]
    name = path[len(prefix) :]
    if name.startswith("@springdoc/") or any(part in ("", ".", "..") for part in name.split("/")):
        return None
    if item["base_digest"] and item["base_digest"] == item["head_digest"]:
        return {"base": [], "head": []}
    checkout = (root / prefix).resolve(strict=True)
    if not checkout.is_relative_to(root.resolve()):
        return None
    diff = git_sources.git(
        checkout,
        "--literal-pathspecs",
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--unified=0",
        before,
        versions[1][1],
        "--",
        name,
    )
    spans = {"base": [], "head": []}
    for match in HUNK.finditer(diff):
        for side, i in (("base", 1), ("head", 3)):
            start, size = int(match[i]), int(match[i + 1] or 1)
            if size:
                spans[side].append(range(start, start + size))
    return spans if any(spans.values()) else None


def line_scope(base, head, root, items):
    """Filter draft eligibility without discarding indirect impacts from the report."""
    cache = {}
    result = {"eligible": [], "unchanged": [], "unavailable": []}
    for i, item in enumerate(items):
        key = (item["path"], item["base_digest"], item["head_digest"])
        if key not in cache:
            try:
                cache[key] = changed_ranges(base, head, root, item)
            except (ValueError, OSError, subprocess.SubprocessError):
                cache[key] = None
        spans = cache[key]
        if spans is None:
            result["unavailable"].append(i)
        elif any(item["line"] in span for span in spans[item["side"]]):
            result["eligible"].append(i)
        else:
            result["unchanged"].append(i)
    return result


def guards(db, path):
    found = defaultdict(list)
    guards = {
        line
        for (line,) in db.execute("SELECT start FROM regions WHERE path=? AND kind IN ('if','loop')", (path,))
    }
    for start, body in db.execute(
        """SELECT start,body FROM chunks JOIN code_search ON code_search.rowid=id
           WHERE path=? ORDER BY start""",
        (path,),
    ):
        for line, text in enumerate(body.split("\n"), start):
            match = GUARD.fullmatch(text)
            if match and line in guards:
                key = text[: match.start(2)].strip(), text[match.end(2) :].strip()
                found[key].append((line, match[2]))
    return found


def changes(base, head, path, old, new):
    if not path.endswith(context.SUFFIXES) or not old or not new:
        return
    before, after = guards(base, path), guards(head, path)
    for key, rows in after.items():
        if len(rows) != 1 or len(before.get(key, [])) != 1:
            continue
        line, op = rows[0]
        original, previous = before[key][0]
        if previous != op:
            yield dict(
                category="changed_guard",
                path=path,
                side="head",
                line=line,
                base_line=original,
                digest=new,
                base_digest=old,
                head_digest=new,
                source="operator:" + previous,
                relation="changed_to",
                target="operator:" + op,
            )


def intent(path):
    """Accept a GitHub PR event or a PR object with optional expanded ticket exports."""
    data = json.loads(read_artifact(path), object_pairs_hook=unique)
    if not isinstance(data, dict) or not isinstance(data.get("tickets", []), list):
        raise ValueError("Expected a PR object with optional ticket array")
    pr = data.get("pull_request", data)
    fields = []
    for row in [pr, *data.get("tickets", [])]:
        if not isinstance(row, dict):
            raise ValueError("Expected a PR or expanded ticket object")
        for name in ("title", "body", "description", "acceptance_criteria"):
            value = row.get(name)
            if value:
                if not isinstance(value, str):
                    raise ValueError("Expected text in PR and ticket fields")
                fields.append(value.strip())
    result = "\n".join(fields)
    if not result or len(result) > 16000:
        raise ValueError("Supply 1–16000 characters of PR and ticket intent")
    return result
