"""Clone and fetch an approved repository list for central indexing. Never check out files."""

import argparse
import json
import os
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from depvoyage.json_util import read_artifact, unique

NAME = re.compile(r"[A-Za-z0-9_][\w.-]{0,99}")


def run(*args, protocols):
    """Allow only the chosen transports. Hooks and prompts stay disabled."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k == "GIT_SSH_COMMAND"}
    env.update(GIT_TERMINAL_PROMPT="0", GIT_ALLOW_PROTOCOL=protocols, GIT_LFS_SKIP_SMUDGE="1")
    return subprocess.run(
        ["git", "-c", "core.hooksPath=/dev/null", *args],
        env=env,
        check=True,
        capture_output=True,
        text=True,
        timeout=1800,
    ).stdout.strip()


def repositories(path):
    rows = json.loads(read_artifact(path), object_pairs_hook=unique)
    result = {}
    for row in rows if isinstance(rows, list) else [None]:
        if not isinstance(row, dict) or not {"name", "url"} <= set(row):
            raise ValueError("Expected a list of name and url objects")
        name, url = row["name"], row["url"]
        if not isinstance(name, str) or not NAME.fullmatch(name) or name in result:
            raise ValueError("Repository names must be unique folder names")
        if not isinstance(url, str) or not re.match(
            r"(?:https://|ssh://|file:///|[\w.-]+@[\w.-]+:)[^\s]+$", url
        ):
            raise ValueError("Expected an HTTPS or SSH URL")
        if re.match(r"https://[^/]*@", url):
            raise ValueError("Keep credentials out of repository URLs")
        result[name] = url
    if not result:
        raise ValueError("Provide at least one repository")
    return result


def update(root, name, url, protocols):
    """Move HEAD to the remote default branch without a worktree."""
    target = root / name
    if not target.exists():
        run("clone", "--quiet", "--no-checkout", "--no-tags", "--", url, str(target), protocols=protocols)
        return "cloned"
    if not (target / ".git").is_dir():
        raise ValueError("Destination is not a Git checkout")
    if run("-C", str(target), "remote", "get-url", "origin", protocols=protocols) != url:
        raise ValueError("Origin differs from the approved URL")
    before = run("-C", str(target), "rev-parse", "HEAD", protocols=protocols)
    run(
        "-C",
        str(target),
        "fetch",
        "--quiet",
        "--prune",
        "--no-tags",
        "origin",
        "+HEAD:refs/depvoyage/head",
        protocols=protocols,
    )
    after = run("-C", str(target), "rev-parse", "refs/depvoyage/head", protocols=protocols)
    if before == after:
        return "current"
    run("-C", str(target), "update-ref", "--no-deref", "HEAD", after, protocols=protocols)
    return "updated"


def sync(path, root, *, parallel=4, allow_local=False):
    """One unavailable remote must not block the others."""
    entries = repositories(path)
    if not allow_local and any(url.startswith("file:") for url in entries.values()):
        raise ValueError("Local URLs need --allow-local")
    protocols = "https:ssh" + (":file" if allow_local else "")
    root.mkdir(mode=0o700, parents=True, exist_ok=True)

    def attempt(item):
        try:
            return item[0], update(root, *item, protocols)
        except subprocess.CalledProcessError:
            return item[0], "failed: git command"
        except (ValueError, OSError, subprocess.TimeoutExpired) as exc:
            return item[0], "failed: " + (str(exc) if isinstance(exc, ValueError) else type(exc).__name__)

    with ThreadPoolExecutor(max_workers=parallel) as pool:
        return dict(pool.map(attempt, entries.items()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "repositories", type=Path, help='JSON list such as [{"name":"orders","url":"https://…"}]'
    )
    parser.add_argument("root", type=Path, help="Folder dedicated to these clones")
    parser.add_argument("--parallel", type=int, default=4, choices=range(1, 17))
    parser.add_argument("--allow-local", action="store_true")
    args = parser.parse_args()
    result = sync(
        args.repositories, args.root.resolve(), parallel=args.parallel, allow_local=args.allow_local
    )
    print(json.dumps(result, indent=2))
    return int(any(value.startswith("failed") for value in result.values()))


if __name__ == "__main__":
    sys.exit(main())
