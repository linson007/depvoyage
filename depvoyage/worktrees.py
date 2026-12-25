"""Discover linked Git checkouts within the user's saved folder scope."""

import hashlib
import json
import os
import re
import sqlite3
import subprocess
from contextlib import ExitStack, closing
from pathlib import Path
from tempfile import TemporaryDirectory


def git(directory, *args):
    # A parent shell or Git hook may have exported a different repository.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1")
    return (
        subprocess.check_output(
            ["git", "-C", str(directory), *args], stderr=subprocess.DEVNULL, env=env, timeout=15
        )
        .decode(errors="replace")
        .rstrip("\n")
    )


def describe(directory):
    marker = directory / ".git"
    common = marker.resolve()
    primary = True
    branch = commit = None
    # Keep ordinary marker-only folders usable without Git. Never let Git's
    # upward search mistake a broken nested checkout for its parent.
    if marker.is_file() or (marker / "HEAD").is_file():
        try:
            top, shared, local = git(
                directory, "rev-parse", "--show-toplevel", "--git-common-dir", "--git-dir"
            ).splitlines()
            if Path(top).resolve() != directory:
                raise ValueError("Git root mismatch")
            common = (directory / shared).resolve()
            primary = common == (directory / local).resolve()
            try:
                branch = git(directory, "symbolic-ref", "--quiet", "--short", "HEAD")
            except subprocess.CalledProcessError:
                pass
            try:
                commit = git(directory, "rev-parse", "--verify", "HEAD^{commit}")
            except subprocess.CalledProcessError:
                pass  # Unborn branch
        except (OSError, subprocess.SubprocessError, ValueError) as exc:
            if marker.is_dir() or not isinstance(exc, subprocess.CalledProcessError):
                raise ValueError(
                    f"Cannot inspect Git checkout {directory}. Check Git and worktree permissions."
                ) from exc
    identity = hashlib.sha256(os.fsencode(common)).hexdigest()
    return identity, {"primary": primary, "branch": branch, "commit": commit}


def inventory(root, skip, only, check=None):
    groups = {}

    def fail(error):
        raise error

    for directory, dirs, files in os.walk(root, onerror=fail):
        if check:
            check()
        path = Path(directory)
        if ".git" in dirs or ".git" in files:
            identity, info = describe(path)
            groups.setdefault(identity, {})[str(path.relative_to(root))] = info
        dirs[:] = sorted(set(dirs) - skip)
        if path == root and only is not None:
            dirs[:] = [name for name in dirs if name in only]
    return groups


def plan(root, skip, only, saved, *, choices=(), switch=None, interactive=False, listing=False, check=None):
    groups = inventory(root, skip, only, check)
    by_id = {g["id"]: (name, g) for name, g in saved.items()}
    requested = set(choices)
    switching = switch[0] if switch else None
    result = {}
    for identity, members in groups.items():
        main = next((path for path, item in members.items() if item["primary"]), None)
        default = "." if "." in members else main
        name, old = by_id.get(identity, (default or min(members), {}))
        if name == switching:
            if switch[1] not in members:
                raise ValueError(
                    "Choose a worktree belonging to this repository within the saved folder scope."
                )
            requested.add(switch[1])
            switching = None
        selected = requested.intersection(members)
        if len(selected) > 1:
            raise ValueError(f"Select just one worktree for {name}.")
        if selected:
            active = selected.pop()
            requested.remove(active)
        elif old:
            active = old["active"]
        else:
            active = default or (next(iter(members)) if len(members) == 1 else None)
        if active not in members:
            message = (
                f"Saved worktree {active!r} is missing for {name!r}."
                if active
                else f"Multiple linked worktrees for {name!r} without a main checkout."
            )
            if interactive:
                from depvoyage.folders import pick

                labels = {path: f"{path} ({item['branch'] or 'detached'})" for path, item in members.items()}
                picked = pick(labels, set(), title=message + " Select one worktree")
                if len(picked) != 1:
                    raise ValueError("Select exactly one worktree.")
                active = picked.pop()
            elif not listing:
                raise ValueError(
                    message + " Run depvoyage init --worktree PATH. Choices: " + ", ".join(sorted(members))
                )
            else:
                active = None
        if name in result:
            raise ValueError(
                "Repository name collision. Reconfigure the workspace with depvoyage init --reconfigure."
            )
        result[name] = {"id": identity, "active": active, "members": members}
    if switching is not None:
        raise ValueError("Choose a repository from depvoyage worktrees list.")
    if requested:
        raise ValueError("Worktree outside the indexed checkout selection: " + ", ".join(sorted(requested)))
    for name, old in saved.items():
        # A removed .git marker must not turn an excluded worktree into loose
        # workspace files on the next refresh.
        if len(old["members"]) > 1 and not listing:
            missing = set(old["members"]) - groups.get(old["id"], {}).keys()
            if any((root / path).is_dir() for path in missing):
                raise ValueError(
                    f"Worktree identity changed for {name!r}. Check the folders or run depvoyage init --reconfigure."
                )
        if (
            old["id"] not in groups
            and (len(old["members"]) > 1 or not old["members"][old["active"]]["primary"])
            and not listing
        ):
            raise ValueError(
                f"Worktree group {name!r} disappeared. Check the checkout or run depvoyage init --reconfigure."
            )
    # A submodule under an excluded checkout is out of scope too. A linked
    # worktree may itself be nested in its own inactive main checkout.
    inactive = excluded(result)
    for name, group in list(result.items()):
        path = group["active"]
        if path and any(str(p) in inactive and str(p) not in group["members"] for p in Path(path).parents):
            if (switch and name == switch[0]) or path in choices:
                raise ValueError("Cannot select a checkout inside an inactive repository.")
            del result[name]
    return result


def excluded(groups):
    return {path for g in groups.values() for path in g["members"] if path != g["active"]}


def load(db):
    row = db.execute("SELECT value FROM metadata WHERE key='worktrees'").fetchone()
    return json.loads(row[0]) if row else {}


def status(directory):
    """Read the index and working tree without changing either one."""
    raw = git(
        directory,
        "-c",
        "core.fsmonitor=false",
        "status",
        "--porcelain=v1",
        "-z",
        "--untracked-files=all",
        "--ignore-submodules=all",
        "--renames",
    )
    entries = iter(raw.split("\0")[:-1])
    for entry in entries:
        code, path = entry[:2], entry[3:]
        previous = next(entries) if "R" in code or "C" in code else None
        if not path.endswith("/"):
            yield code, path, previous


def revision(directory, ref):
    if ref != "HEAD" and not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", ref):
        if not re.fullmatch(r"[\w./-]+", ref) or ".." in ref or ref.startswith("-"):
            raise ValueError("Use a local branch name, HEAD or a full commit ID.")
        else:
            ref = "refs/heads/" + ref
    try:
        return git(directory, "rev-parse", "--verify", "--end-of-options", ref + "^{commit}")
    except subprocess.CalledProcessError as exc:
        raise ValueError(f"Unknown commit or local branch: {ref}") from exc


def compare_source(directory, ref, exclude, path, line):
    """Show retained lines from a pinned commit, even for a deleted file."""
    from depvoyage import context, engine

    if type(line) is not int or not 1 <= line <= 100000000:
        raise ValueError("Choose a valid source line.")
    commit = revision(directory, ref)
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "source")) as db:
        engine.index(db, directory, git_mode=True, pins=[commit], exclude=exclude, code=True)
        return context.file_at(db, path, commit, line=max(1, line - 6), count=24)


def compare(directory, base, head, exclude, *, merge_base=False):
    """Read committed Git objects into two independent, disposable indexes."""
    from depvoyage import engine, review, impact, services

    with TemporaryDirectory() as tmp, ExitStack() as stack:
        base, head = revision(directory, base), revision(directory, head)
        if merge_base:
            base = git(directory, "merge-base", base, head)
        snapshots = []
        for label, ref in (("base", base), ("head", head)):
            db = stack.enter_context(closing(sqlite3.connect(Path(tmp) / label)))
            engine.index(db, directory, git_mode=True, pins=[ref], exclude=exclude)
            # Each disposable snapshot represents one checkout, just like a managed root.
            db.execute("INSERT OR REPLACE INTO metadata VALUES('root_checkout',?)", (directory.name,))
            db.execute("INSERT OR REPLACE INTO metadata VALUES('checkout_stats','{}')")
            db.commit()
            snapshots.append(db)
        report = review.compare(*snapshots)
        changed = report["changed"]
        report["impact"] = {}
        report["diff"] = {}
        if changed:
            numstat = git(
                directory,
                "diff",
                "--numstat",
                "-z",
                "--no-renames",
                "--no-ext-diff",
                "--no-textconv",
                base,
                head,
                "--",
            )
            indexed = set(changed)
            for row in numstat.rstrip("\0").split("\0"):
                added, removed, path = row.split("\t", 2)
                if path in indexed:
                    report["diff"][path] = dict(added=added, removed=removed)
        reviewers = set()
        present = {}
        for side, db in zip(("base", "head"), snapshots):
            files = {p for (p,) in db.execute("SELECT path FROM files")}
            present[side] = files
            paths = [p for p in changed if p in files]
            if paths:
                catalog = services.Catalog(db)
                reviewers.update(owner for p in paths for owner in catalog.owners(p)[0])
                report["impact"][side] = impact.from_paths(db, paths, suggest=True)
                report["impact"][side]["changed_services"] = sorted({catalog.service(p) for p in paths})
        report["file_status"] = {
            p: "added" if p not in present["base"] else "deleted" if p not in present["head"] else "modified"
            for p in changed
        }
        report["reviewers"] = sorted(reviewers)
        return report


def roots(groups):
    """Scan the workspace plus selected trees nested inside their inactive siblings."""
    result = {"."}
    for group in groups.values():
        active = group["active"]
        if active and any(str(parent) in group["members"] for parent in Path(active).parents):
            result.add(active)
    return result
