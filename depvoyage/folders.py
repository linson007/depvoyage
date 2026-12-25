"""Folder choices for managed filesystem indexes."""

import json
import os
import sys

from depvoyage import engine, json_util, services


def children(root):
    return {
        path.name: (path / ".git").exists()
        for path in sorted(root.iterdir())
        if path.name not in engine.SKIP and not path.is_symlink() and path.is_dir()
    }


def selected(root, scope):
    if "team_hosts" in scope:
        available = children(root)
        if any(not available.get(n) for n in scope["only"]):
            raise ValueError("A team checkout is missing. Restore it or reinitialize with --team-config.")
    if scope.get("repos_only"):
        if (root / ".git").exists():
            return None
        repos = {name for name, repo in children(root).items() if repo}
        if not repos:
            raise ValueError("No Git repositories found directly under this folder.")
        return repos
    return set(scope["only"]) if "only" in scope else None


def saved(db):
    row = db.execute("SELECT value FROM metadata WHERE key='folder_selection'").fetchone()
    return json.loads(row[0]) if row else None


def team(root, path):
    """A portable checkout list. Never accept local paths or executable settings."""
    data = json.loads(json_util.read_artifact(path), object_pairs_hook=json_util.unique)
    if not isinstance(data, dict) or set(data) != {"repositories", "hosts"}:
        raise ValueError("Expected repositories and hosts in the team configuration")
    names, hosts = data["repositories"], data["hosts"]
    available = children(root)
    if (
        not isinstance(names, list)
        or not names
        or any(not isinstance(n, str) or not available.get(n) for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError("Select distinct immediate Git checkouts available below the workspace")
    if not isinstance(hosts, dict) or any(
        not services.HOST.fullmatch(h) or target not in names for h, target in hosts.items()
    ):
        raise ValueError("Map lowercase HTTP hosts to selected checkout names")
    return {"only": sorted(names), "team_hosts": hosts}


def choose(root, args, previous):
    if getattr(args, "team_config", None):
        return team(root, args.team_config)
    if args.all_folders:
        return {}
    if args.only or args.exclude:
        names = sorted(set(args.only or args.exclude))
        if args.only:
            unknown = set(names) - children(root).keys() - {"."}
            if unknown:
                raise ValueError(f"Unknown or skipped top-level folders: {sorted(unknown)}")
            return {"only": names}
        if any(not name or "/" in name or name in (".", "..") for name in names):
            raise ValueError("--exclude expects a directory name")
        return {"exclude": names}
    if args.repos_only:
        return {"repos_only": True}
    if previous is not None and not args.reconfigure:
        return previous
    if args.yes or not sys.stdin.isatty():
        if args.reconfigure:
            raise ValueError("Use --reconfigure interactively or specify --only, --exclude or --repos-only.")
        return {}
    checkout = (root / ".git").exists()
    if checkout and not args.reconfigure:
        return {}
    entries = children(root)
    if not entries:
        return {}
    labels = {name: f"{name!r}/  {'Git repository' if repo else 'Folder'}" for name, repo in entries.items()}
    labels["."] = "Files directly in this folder"
    repos = {name for name, repo in entries.items() if repo}
    if previous is not None:
        checked = set(labels)
        if previous.get("repos_only") and not checkout:
            checked = repos
        elif "only" in previous:
            checked.intersection_update(previous["only"])
        checked.difference_update(previous.get("exclude", []))
    else:
        checked = set(labels) if checkout or not repos else repos
    choices = pick(labels, checked)
    if not choices:
        raise ValueError("Select at least one folder or root files.")
    return {"only": sorted(choices)}


def pick(labels, checked, *, title="Select what to index", optional=False, notes=()):
    if sys.stdout.isatty() and os.environ.get("TERM") not in (None, "", "dumb"):
        try:
            import curses
        except ImportError:
            pass
        else:
            try:
                return curses.wrapper(menu, labels, checked.copy(), title, optional, notes)
            except curses.error:
                pass
    print(title)
    for note in notes:
        print(note)
    options = {str(i): name for i, name in enumerate(labels, 1)}
    for number, (name, label) in enumerate(labels.items(), 1):
        print(f"{number}. [{'x' if name in checked else ' '}] {label}")
    while True:
        hint = "Enter or S to skip" if optional else "Enter to accept"
        reply = input(f"{hint}, A for all, or list numbers to include (e.g. 1,3): ").strip()
        if optional and reply.lower() == "s":
            return set()
        if not reply:
            return checked
        if reply.lower() == "a":
            return set(labels)
        numbers = reply.replace(",", " ").split()
        if numbers and all(n in options for n in numbers):
            return {options[n] for n in numbers}


def menu(screen, labels, checked, title, optional, notes):
    import curses

    names = list(labels)
    cursor = 0
    while True:
        height, width = screen.getmaxyx()
        if height < 5 + len(notes) or width < 24:
            raise curses.error()
        screen.erase()
        screen.addnstr(0, 0, f"{title} ({len(checked)}/{len(names)})", width - 1)
        for row, note in enumerate(notes, 1):
            screen.addnstr(row, 0, note, width - 1)
        visible = height - 3 - len(notes)
        start = max(0, cursor - visible + 1)
        for row, name in enumerate(names[start : start + visible], 1 + len(notes)):
            line = f"[{'x' if name in checked else ' '}] {labels[name]}"
            screen.addnstr(row, 0, line, width - 1, curses.A_REVERSE if name == names[cursor] else 0)
        screen.addnstr(height - 2, 0, "Up/down move   Space toggle   A all   N none", width - 1)
        footer = "Enter continue   S skip" if optional else "Enter continue   Q cancel"
        screen.addnstr(height - 1, 0, footer, width - 1)
        key = screen.getch()
        if key in (curses.KEY_UP, ord("k")):
            cursor = (cursor - 1) % len(names)
        elif key in (curses.KEY_DOWN, ord("j")):
            cursor = (cursor + 1) % len(names)
        elif key == ord(" "):
            checked.symmetric_difference_update([names[cursor]])
        elif key in (ord("a"), ord("A")):
            checked.update(names)
        elif key in (ord("n"), ord("N")):
            checked.clear()
        elif optional and key in (ord("s"), ord("S"), ord("q"), ord("Q"), 27):
            return set()
        elif key in (ord("q"), ord("Q"), 27):
            raise ValueError("Folder selection cancelled.")
        elif key in (10, 13, curses.KEY_ENTER) and (checked or optional):
            return checked
