"""Read committed source blobs without walking worktrees."""

import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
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


def changes(repo, previous, head, skip):
    if previous:
        raw = git(
            repo, "diff", "--raw", "--no-abbrev", "--no-renames", "--no-ext-diff", "-z", previous, head, "--"
        )
        items = iter(raw.split(b"\0")[:-1])
        for header, name in zip(items, items):
            _, mode, _, oid, _ = header.split()
            yield from entry(name, mode, oid, skip)
    else:
        for record in git(repo, "ls-tree", "-rz", head).split(b"\0")[:-1]:
            header, name = record.split(b"\t", 1)
            mode, _, oid = header.split()
            yield from entry(name, mode, oid, skip)


def entry(name, mode, oid, skip):
    path = name.decode(errors="replace")
    if supported(path):
        path = name.decode()
        if not skip.intersection(Path(path).parts[:-1]):
            yield path, oid if mode.startswith(b"100") else None


def blobs(repo, entries):
    """One persistent Git process, at most one outstanding request."""
    with subprocess.Popen(
        ["git", "-C", str(repo), "cat-file", "--batch"], stdin=subprocess.PIPE, stdout=subprocess.PIPE
    ) as proc:
        for path, oid in entries:
            if oid is None:
                yield path, None
                continue
            proc.stdin.write(oid + b"\n")
            proc.stdin.flush()
            header = proc.stdout.readline().split()
            if header[:2] != [oid, b"blob"]:
                raise ValueError(f"Missing Git blob for {path}")
            data = proc.stdout.read(int(header[2]))
            if proc.stdout.read(1) != b"\n":
                raise ValueError(f"Incomplete Git blob for {path}")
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
    count = 0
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
        if count >= 100:
            break
        count += 1
        diff = git(
            repo,
            "--literal-pathspecs",
            "diff",
            "--no-ext-diff",
            "--no-textconv",
            "--no-color",
            "--no-renames",
            "--unified=0",
            parent,
            head,
            "--",
            name,
        )
        for match in re.finditer(rb"^@@ -[0-9,]+ \+([0-9]+)(?:,([0-9]+))? @@", diff, re.M):
            start, size = int(match[1]), int(match[2] or 1)
            if size:
                db.execute(
                    "INSERT INTO changes_at_head VALUES(?,?,?,?,?)",
                    (prefix + name, prefix, parent, start, start + size - 1),
                )
