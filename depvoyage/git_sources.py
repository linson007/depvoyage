"""Read committed source blobs without walking worktrees."""

import hashlib
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from heapq import merge
from itertools import groupby
from operator import itemgetter
from pathlib import Path

from depvoyage.extractors import supported


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def repositories(root, skip):
    if (root / ".git").exists():
        return {"": root}
    repos = {
        p.name + "/": p
        for p in sorted(root.iterdir())
        if p.name not in skip and not p.is_symlink() and (p / ".git").exists()
    }
    if not repos:
        raise ValueError("Expected a Git checkout or a directory of Git checkouts")
    return repos


def revision(repo):
    return git(repo, "rev-parse", "--verify", "HEAD^{commit}").decode().strip()


def heads(repos):
    """Resolve each checkout once. Keep SQLite and blob reads on the caller thread."""
    if len(repos) < 2:
        return {prefix: revision(repo) for prefix, repo in repos.items()}
    with ThreadPoolExecutor(max_workers=8) as workers:
        return dict(zip(repos, workers.map(revision, repos.values())))


def path_key(path):
    return hashlib.sha256(path).digest()


def tracked_changes(repo, previous, head):
    if previous:
        raw = git(
            repo, "diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "-z", previous, head, "--"
        )
        items = iter(raw.split(b"\0")[:-1])
        for header, name in zip(items, items):
            _, mode, _, oid, _ = header.split()
            yield name, mode, oid
    else:
        for record in git(repo, "ls-tree", "-rz", head).split(b"\0")[:-1]:
            header, name = record.split(b"\t", 1)
            mode, _, oid = header.split()
            yield name, mode, oid


def changes(repo, previous, head, skip, *, inventory=None, prefix=""):
    """Count even excluded paths, without storing their names or reading their contents."""
    if inventory is not None:
        if not previous:
            inventory.execute("DELETE FROM git_inventory WHERE prefix=?", (prefix,))
        inventory.execute("INSERT OR REPLACE INTO git_inventory VALUES(?,?,?)", (prefix, b"", head))
    for name, mode, oid in tracked_changes(repo, previous, head):
        if inventory is not None:
            key = path_key(prefix.encode() + name)
            if mode == b"000000":
                inventory.execute("DELETE FROM git_inventory WHERE prefix=? AND key=?", (prefix, key))
            else:
                inventory.execute(
                    "INSERT OR REPLACE INTO git_inventory VALUES(?,?,?)", (prefix, key, mode + oid)
                )
        yield from entry(name, mode, oid, skip)


def inventory_available(db, revisions):
    from depvoyage.change_evidence import restricted

    if (
        not revisions
        or restricted(db)
        or not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='git_inventory'"
        ).fetchone()
    ):
        return False
    return dict(db.execute("SELECT prefix, object FROM git_inventory WHERE key=X''")) == revisions


def path_coverage(base, head, changed):
    """Compare private pinned Git inventories independently of parser support."""
    for db in (base, head):
        if not inventory_available(db, dict(db.execute("SELECT prefix,head FROM revisions"))):
            return None
    reviewed = {path_key(p.encode()) for p in changed}
    total = covered = 0
    sql = "SELECT prefix,key,object FROM git_inventory WHERE key!=X'' ORDER BY prefix,key"
    key = itemgetter(0, 1)
    rows = merge(base.execute(sql), head.execute(sql), key=key)
    for (_, digest), entries in groupby(rows, key):
        if next(entries) != next(entries, None):
            total += 1
            covered += digest in reviewed
    return dict(git=total, reviewed=covered, omitted=total - covered)


def entry(name, mode, oid, skip):
    path = name.decode(errors="replace")
    if supported(path):
        path = name.decode()
        if not skip.intersection(Path(path).parts[:-1]):
            yield path, oid if mode.startswith(b"100") else None


def blobs(repo, entries):
    """One persistent Git process, at most one outstanding request."""
    # Repeated Git objects share bytes within this batch. Parsing remains path-specific.
    cache = {}
    used = 0
    with subprocess.Popen(
        ["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        for path, oid in entries:
            if oid is None:
                yield path, None
                continue
            if oid in cache:
                yield path, cache[oid]
                continue
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if header[:2] != [oid, b"blob"]:
                raise ValueError(f"Missing Git blob for {path}")
            data = proc.stdout.read(int(header[2]))
            if proc.stdout.read(1) != b"\n":
                raise ValueError(f"Incomplete Git blob for {path}")
            if len(data) <= 1024 * 1024:
                while len(cache) >= 256 or used + len(data) > 8 * 1024 * 1024:
                    used -= len(cache.pop(next(iter(cache))))
                cache[oid] = data
                used += len(data)
            yield path, data
    if proc.returncode:
        raise subprocess.CalledProcessError(proc.returncode, proc.args)


def index_changes(db, repo, prefix, head, skip):
    """Cache only current-side hunk locations. Never store patches, subjects or authors."""

    db.execute("DELETE FROM changes_at_head WHERE prefix=?", (prefix,))
    parents = git(repo, "rev-list", "--parents", "-1", head).split()
    if len(parents) < 2:
        return
    parent = parents[1].decode()
    names = []
    raw = git(
        repo,
        "diff",
        "--no-renames",
        "--no-ext-diff",
        "--no-textconv",
        "--diff-filter=M",
        "--name-only",
        "-z",
        parent,
        head,
        "--",
    )
    for item in raw.split(b"\0")[:-1]:
        name = item.decode(errors="replace")
        if not supported(name) or skip.intersection(Path(name).parts[:-1]) or name.endswith(".jsonl"):
            continue
        names.append(name)
        if len(names) >= 100:
            break
    if not names:
        return
    # Both diffs use the same ordering and filters. Bind hunks to the NUL
    # delimited names, never to the potentially quoted patch header.
    patch = git(
        repo,
        "--literal-pathspecs",
        "diff",
        "--no-ext-diff",
        "--no-textconv",
        "--no-color",
        "--no-renames",
        "--diff-filter=M",
        "--unified=0",
        parent,
        head,
        "--",
        *names,
    )
    sections = re.split(rb"^diff --git ", patch, flags=re.MULTILINE)[1:]
    if len(sections) != len(names):
        raise ValueError("Git patch count does not match changed paths")
    for name, diff in zip(names, sections):
        for match in re.finditer(rb"^@@ -[0-9,]+ \+([0-9]+)(?:,([0-9]+))? @@", diff, re.MULTILINE):
            start, size = int(match[1]), int(match[2] or 1)
            if size:
                db.execute(
                    "INSERT INTO changes_at_head VALUES(?,?,?,?,?)",
                    (prefix + name, prefix, parent, start, start + size - 1),
                )


def index_history(db, repo, prefix, head, skip, subjects):
    """Record which recent commits touched each file. Never store authors or patches."""
    if prefix:
        db.execute("DELETE FROM history WHERE path>=? AND path<?", (prefix, prefix[:-1] + "0"))
    else:
        db.execute("DELETE FROM history")
    # A shallow boundary looks like an initial commit adding every file.
    # Two boundary parents of a merge otherwise make unrelated tests co-change.
    shallow = git(repo, "rev-parse", "--is-shallow-repository").strip() == b"true"
    raw = git(
        repo,
        "-c",
        "core.quotePath=false",
        "log",
        "-n200",
        "--no-merges",
        *(["--min-parents=1"] if shallow else []),
        "--no-renames",
        "--no-show-signature",
        "--format=%x00%H%x09%ct%x09%s",
        "--name-only",
        head,
        "--",
    )
    counts = {}
    for record in raw.decode(errors="replace").split("\0")[1:]:
        header, _, names = record.partition("\n")
        commit, at, subject = header.split("\t", 2)
        for name in filter(None, names.split("\n")):
            if counts.get(name, 0) >= 20 or not supported(name) or skip.intersection(Path(name).parts[:-1]):
                continue
            counts[name] = counts.get(name, 0) + 1
            db.execute(
                "INSERT INTO history VALUES(?,?,?,?)",
                (prefix + name, commit, int(at), subject[:200] if subjects else None),
            )


def pinned_heads(repos, pins):
    """Pins are full commit IDs. Never interpret user input as a revision expression."""
    if not pins:
        return heads(repos)
    result = {}
    for pin in pins:
        repo, sep, oid = pin.rpartition("=")
        prefix = repo + "/" if sep else ""
        if prefix in result or prefix not in repos or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", oid):
            raise ValueError("Expected unique [checkout=]full_commit_sha pins")
        if git(repos[prefix], "cat-file", "-t", oid).strip() != b"commit":
            raise ValueError("Expected a commit object")
        result[prefix] = oid
    if result.keys() != repos.keys():
        raise ValueError("Pin every checkout to avoid mixing deployed revisions with HEAD")
    return result
