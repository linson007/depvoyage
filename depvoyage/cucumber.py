"""Opt-in, local Cucumber step hints for an indexed Git comparison."""

import hashlib
import re
import subprocess
from collections import Counter, defaultdict
from functools import lru_cache

from depvoyage import context, languages

PACKAGE = "io.cucumber.java.en"
KEYWORDS = {"Given", "When", "Then", "And", "But"}
PARAMETERS = {
    "string": re.compile(r"""(?:"[^"\\]*"|'[^'\\]*')"""),
    "int": re.compile(r"-?[0-9]+"),
    "long": re.compile(r"-?[0-9]+"),
    "float": re.compile(r"-?[0-9]+(?:\.[0-9]+)?"),
    "double": re.compile(r"-?[0-9]+(?:\.[0-9]+)?"),
    "word": re.compile(r"\S+"),
}
MAX_STEPS = 5000


def expression(value):
    """Interpret only a literal subset. Never compile a project-provided pattern."""
    if not value or len(value) > 1024 or value.startswith("^") or value.endswith("$"):
        return None
    parts = re.split(r"\{([a-z]+)\}", value)
    if any(re.search(r"[{}()/\\]", part) for part in parts[::2]):
        return None
    if any(name not in PARAMETERS for name in parts[1::2]):
        return None
    for name, suffix in zip(parts[1::2], parts[2::2]):
        if name != "string" and suffix and not suffix.startswith(" "):
            return None
    if len(parts) > 3 and any(not s for s in parts[2:-1:2]):
        return None
    return parts


def matches(parts, step):
    if not step.startswith(parts[0]):
        return False
    pos = len(parts[0])
    for name, suffix in zip(parts[1::2], parts[2::2]):
        found = PARAMETERS[name].match(step, pos)
        if not found or not step.startswith(suffix, found.end()):
            return False
        pos = found.end() + len(suffix)
    return pos == len(step)


def definitions(source):
    tree = languages.parser("java").parse(source)
    if tree.root_node.has_error:
        raise ValueError("Cannot read Java step definitions")
    imports = set()
    shadowed = set()
    for node in tree.root_node.named_children:
        if node.type == "import_declaration":
            imports.add(languages.text(node).split()[-1].rstrip(";"))
        elif node.type == "annotation_type_declaration":
            shadowed.add(languages.text(languages.field(node, "name")))
    pending = [tree.root_node]
    while pending:
        node = pending.pop()
        if node.type != "method_declaration":
            pending.extend(reversed(node.named_children))
            continue
        for modifiers in node.named_children:
            if modifiers.type != "modifiers":
                continue
            for item in modifiers.named_children:
                if item.type != "annotation":
                    continue
                name = languages.text(languages.field(item, "name"))
                package, _, short = name.rpartition(".")
                if short not in KEYWORDS:
                    continue
                if package:
                    if package != PACKAGE:
                        continue
                elif short in shadowed:
                    continue
                elif f"{PACKAGE}.{short}" not in imports and not (
                    f"{PACKAGE}.*" in imports
                    and not any(s.endswith((".*", "." + short)) and s != PACKAGE + ".*" for s in imports)
                ):
                    continue
                args = languages.field(item, "arguments").named_children
                value = languages.string(args[0]) if len(args) == 1 else None
                line = item.start_point.row + 1
                # A single optional literal ending, such as "item(s)".
                ending = re.search(r"\(([A-Za-z]+)\)$", value) if value else None
                if ending:
                    stem = value[: ending.start()]
                    short_form = expression(stem)
                    long_form = expression(stem + ending[1])
                    if short_form and long_form:
                        yield line, short_form
                        yield line, long_form
                        continue
                yield line, expression(value)


def glue(db):
    """Read only retained, indexed Java. Reassemble chunks in source order."""
    paths = db.execute(
        """SELECT DISTINCT path, digest FROM chunks JOIN code_search ON code_search.rowid=chunks.id
           JOIN files USING(path) WHERE code_search MATCH 'body:cucumber'
           AND path GLOB '*.java' AND error IS NULL ORDER BY path"""
    )
    by_word = defaultdict(list)
    skipped = 0
    for path, digest in paths:
        rows = db.execute(
            """SELECT body FROM chunks JOIN code_search ON code_search.rowid=id
               WHERE path=? ORDER BY start""",
            (path,),
        )
        source = "\n".join(row[0] for row in rows)
        for line, parts in definitions(source.encode()):
            if not parts:
                skipped += 1
                continue
            word, space, _ = parts[0].partition(" ")
            key = word if space or len(parts) == 1 else ""
            by_word[key].append((parts, dict(path=path, line=line, digest=digest)))
    return by_word, skipped


def steps(source):
    """English step lines only. Exclude descriptions, tables and doc strings."""
    active = False
    fence = None
    for line, raw in enumerate(source.splitlines(), 1):
        text = raw.strip()
        if fence:
            if text == fence:
                fence = None
        elif text.startswith(('"""', "```")):
            fence = text[:3]
        elif text.startswith(("Feature:", "Rule:", "Examples:", "Scenarios:")):
            active = False
        elif text.startswith(
            ("Background:", "Scenario:", "Scenario Outline:", "Scenario Template:", "Example:")
        ):
            active = True
        elif active and (match := re.fullmatch(r"(?:Given|When|Then|And|But|\*)\s+(.+)", text)):
            yield line, match[1]


def scan(db, files, prefix):
    lookup, skipped = glue(db)

    @lru_cache(maxsize=512)
    def find(step):
        if len(step) > 2048 or re.search(r"<[^>]+>", step):
            return "unsupported", []
        hits = []
        for key in (step.partition(" ")[0], ""):
            for parts, location in lookup.get(key, ()):
                if matches(parts, step):
                    hits.append(location)
                    if len(hits) == 2:
                        return "ambiguous", hits
        return ("inferred" if hits else "unresolved"), hits

    counts = Counter()
    reports = []
    for path, data in files:
        rows = []
        for line, step in steps(data.decode("utf-8-sig")):
            if sum(counts.values()) >= MAX_STEPS:
                raise ValueError("Too many changed feature steps")
            state, locations = find(step)
            counts[state] += 1
            rows.append(dict(line=line, status=state, definitions=locations))
        reports.append(
            dict(
                path=prefix + path,
                digest=hashlib.sha256(data).hexdigest(),
                status="partial" if rows else "no_recognized_steps",
                steps=rows,
            )
        )
    return dict(files=reports, counts=dict(counts), unsupported_definitions=skipped)


def compare(repo, base, head, report):
    """Read changed feature blobs from the two pinned commits without consulting the worktree."""
    before, after = report["base_revisions"], report["head_revisions"]
    if (
        report["path_coverage"] is None
        or len(before) != 1
        or before.keys() != after.keys()
        or not all(context.active(db) for db in (base, head))
    ):
        raise ValueError("Expected two private single-repository Git indexes with source retention")
    prefix = next(iter(before))
    start, end = before[prefix], after[prefix]
    if not all(re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", sha) for sha in (start, end)):
        raise ValueError("Expected pinned commits")

    def git(*args):
        return subprocess.check_output(
            ["git", "--no-replace-objects", "-C", str(repo), *args], stderr=subprocess.DEVNULL
        )

    def files(sha):
        # Select by the raw path bytes. Never use a proposed filename as a Git argument.
        total = 0
        for row in git("ls-tree", "-rlz", sha).split(b"\0")[:-1]:
            header, name = row.split(b"\t", 1)
            if name not in changed:
                continue
            mode, kind, oid, size = header.split()
            if not mode.startswith(b"100") or kind != b"blob":
                raise ValueError("Expected regular features")
            total += int(size)
            if total > 8 * 1024 * 1024:
                raise ValueError("Feature input exceeds 8 MiB")
            yield name.decode(), git("cat-file", "blob", oid.decode())

    try:
        changed = {
            p
            for p in git(
                "diff", "--no-renames", "--no-ext-diff", "--name-only", "-z", start, end, "--"
            ).split(b"\0")
            if p.endswith(b".feature")
        }
        if len(changed) > 100:
            raise ValueError("Too many changed features")
        if not changed:
            return {}
        return {"base": scan(base, files(start), prefix), "head": scan(head, files(end), prefix)}
    except (subprocess.CalledProcessError, ImportError) as exc:
        raise ValueError("Check pinned Git history and the Java parser") from exc
