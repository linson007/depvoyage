"""Find occurrences in the source retained by the private dashboard."""

import re
from bisect import bisect_right
from fnmatch import fnmatchcase
from itertools import chain, groupby

from depvoyage import context

PAGE_SIZE = 25
LINE_WIDTH = 400


def retained_paths(db, first="", folder=""):
    sql = """SELECT path,digest FROM files WHERE path>=?
             AND EXISTS (SELECT 1 FROM chunks WHERE chunks.path=files.path)"""
    params = [first]
    if folder:
        prefix = folder + "/"
        sql += " AND path>=? AND path<?"
        params.extend((prefix, folder + "0"))  # "0" immediately follows "/" in SQLite's binary order.
    return db.execute(sql + " ORDER BY path", params)


def retained_source(db, path):
    return "\n".join(
        body
        for (body,) in db.execute(
            """SELECT body FROM chunks JOIN code_search ON id=code_search.rowid
               WHERE path=? ORDER BY start""",
            (path,),
        )
    )


def masks_for(spec):
    masks = [mask.strip() for mask in spec.split(",") if mask.strip()]
    if len(masks) > 32 or "!" in masks:
        raise ValueError("Use up to 32 comma-separated file masks. Add a pattern after !.")
    include = [mask for mask in masks if not mask.startswith("!")]
    exclude = [mask[1:] for mask in masks if mask.startswith("!")]

    def allows(path):
        name = path.rsplit("/", 1)[-1]

        def matches(mask):
            # Only * and ? are special, including in filenames containing brackets.
            return fnmatchcase(path if "/" in mask else name, mask.replace("[", "[[]"))

        return (not include or any(map(matches, include))) and not any(map(matches, exclude))

    return allows


def pattern_for(query, regex, match_case, whole_words):
    if regex:
        try:
            import re2
        except ImportError as exc:
            raise ValueError(
                "Install the regex extra: pip install 'depvoyage[regex]'. Restart the dashboard."
            ) from exc
        options = re2.Options()
        options.log_errors = False
        options.case_sensitive = match_case
        try:
            return re2.compile("(?m)" + query, options=options)
        except re2.error as exc:
            raise ValueError("Invalid or unsupported RE2 pattern. Check the syntax and try again.") from exc
    literal = re.escape(query)
    if whole_words:
        literal = r"(?<!\w)" + literal + r"(?!\w)"
    return re.compile(literal, 0 if match_case else re.IGNORECASE)


def matching_lines(source, pattern):
    found = iter(pattern.finditer(source))
    first = next(found, None)
    if first is None:
        return
    offsets = [0, *(m.end() for m in re.finditer("\n", source))]
    lines = source.split("\n")
    matches = ((bisect_right(offsets, m.start()) - 1, m.span()) for m in chain((first,), found))
    for index, group in groupby(matches, key=lambda match: match[0]):
        yield index, group, offsets, lines


def snippet(index, group, offsets, lines):
    _, (first, end) = next(group)
    start = first
    left = max(0, first - offsets[index] - 80)
    visible = [(first, end)]
    count = 1
    for _, (start, end) in group:
        count += 1
        if start <= offsets[index] + left + LINE_WIDTH:
            visible.append((start, end))
    last = bisect_right(offsets, max(start, end - 1)) - 1
    stop = min(len(lines), max(index + 3, min(index + 7, last + 3)))
    rows = []
    for i in range(max(0, index - 2), stop):
        crop = left if i == index else 0
        text = lines[i][crop : crop + LINE_WIDTH]
        origin = offsets[i] + crop
        spans = []
        for start, end in visible:
            a, b = max(0, start - origin), min(len(text), end - origin)
            if (
                a < b
                or origin <= start <= origin + len(text)
                and (start == end or start == offsets[i] + len(lines[i]))
            ):
                spans.append([a, b])
        rows.append(
            {
                "line": i + 1,
                "text": text,
                "spans": spans,
                "left": crop,
                "clipped": crop + len(text) < len(lines[i]),
            }
        )
    clipped = last >= stop or any(row["left"] or row["clipped"] for row in rows)
    return {"line": index + 1, "count": count, "lines": rows, "clipped": clipped}


def find(db, query, *, regex=False, match_case=False, whole_words=False, folder="", masks="", after=None):
    if not context.active(db):
        raise ValueError("Source search disabled. Index with --code first.")
    if not isinstance(query, str) or not 0 < len(query) <= 2000 or "\0" in query:
        raise ValueError("Enter a search of 1 to 2,000 characters.")
    if any(type(flag) is not bool for flag in (regex, match_case, whole_words)) or regex and whole_words:
        raise ValueError("Use Whole words with text search.")
    if not isinstance(folder, str) or not isinstance(masks, str) or max(len(folder), len(masks)) > 1000:
        raise ValueError("Enter an indexed folder and file masks of at most 1,000 characters.")
    folder = folder.strip()
    if folder.startswith("/"):
        raise ValueError("Use a folder relative to the workspace root, such as orders or orders/tests.")
    folder = folder.rstrip("/")
    if folder == ".":
        folder = ""
    if folder and any(part in ("", ".", "..") for part in folder.split("/")):
        raise ValueError("Use a folder relative to the workspace root, such as orders or orders/tests.")
    if after is not None and (
        not isinstance(after, list)
        or len(after) != 2
        or not isinstance(after[0], str)
        or type(after[1]) is not int
        or after[1] < 1
    ):
        raise ValueError("Run the search again to restart pagination.")

    allows = masks_for(masks)
    pattern = pattern_for(query, regex, match_case, whole_words)
    first, line = after or ("", 0)
    groups = []
    size = 0
    for path, digest in retained_paths(db, first, folder):
        if not allows(path):
            continue
        source = retained_source(db, path)
        for index, group, offsets, lines in matching_lines(source, pattern):
            if path == first and index < line:
                continue
            if size == PAGE_SIZE:
                previous = groups[-1]
                return {"files": groups, "after": [previous["path"], previous["matches"][-1]["line"]]}
            if not groups or groups[-1]["path"] != path:
                groups.append({"path": path, "digest": digest, "matches": []})
            groups[-1]["matches"].append(snippet(index, group, offsets, lines))
            size += 1
    return {"files": groups, "after": None}
