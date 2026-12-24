"""Conservative review hints from retained source and exported PR metadata."""

import json
import re
from collections import defaultdict

from depvoyage import context
from depvoyage.json_util import read_artifact, unique

# Match one simple comparison on a control-flow line. Do not include source in reports.
GUARD = re.compile(
    r"^\s*(?:else\s+)?(?:if|elif|while)\b\s*\(?\s*([\w.]+)\s*"
    r"(===|!==|==|!=|>=|<=|>|<)\s*([\w.]+)\s*\)?\s*[:{]?\s*$"
)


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
