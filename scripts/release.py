"""Deterministic release numbers for the first-parent history of main."""

import argparse
import json
import re
import subprocess
from pathlib import Path

# The last main commit before this series. Start a new series by
# setting the anchor to the previous main tip and changing the patch baseline.
ANCHOR = "02e28a01b728989ab5384ed7a6b85bfd4e40c1da"
SERIES = "0.14"
FIRST_PATCH = 0


def git(*args):
    return subprocess.check_output(["git", *args], text=True).strip()


def history():
    commits = git("rev-list", "--first-parent", "HEAD").splitlines()
    if ANCHOR not in commits:
        raise SystemExit("Missing release anchor on first-parent history. Fetch full main history.")
    return list(reversed(commits[: commits.index(ANCHOR)]))


def version(number):
    return f"{SERIES}.{FIRST_PATCH + number - 1}"


def plan(commits, before):
    if before == ANCHOR:
        start = 0
    elif before in commits:
        start = commits.index(before) + 1
    else:
        raise SystemExit("Previous main tip missing from release history. Check for a forced push.")
    return [{"sha": sha, "tag": "v" + version(i)} for i, sha in enumerate(commits, 1) if i > start]


def stamp(number, tag=None):
    if not number:
        raise SystemExit("No new commit after the release anchor")
    target = version(number)
    if tag and tag != "v" + target:
        raise SystemExit(f"Expected v{target}, got {tag}")
    files = {
        "depvoyage/__init__.py": "__version__ = ",
        "deploy/helm/depvoyage/Chart.yaml": "appVersion: ",
    }
    updates = {}
    for name, prefix in files.items():
        path = Path(name)
        body, count = re.subn(
            rf'^{re.escape(prefix)}"\d+\.\d+\.\d+"$',
            f'{prefix}"{target}"',
            path.read_text(),
            flags=re.MULTILINE,
        )
        if count != 1:
            raise SystemExit(f"Expected one version field in {name}")
        updates[path] = body
    for path, body in updates.items():
        path.write_text(body)
    print(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--plan", metavar="BEFORE", help="List new main commits and their tags")
    mode.add_argument("--next", action="store_true", help="Prepare the next commit in this checkout")
    mode.add_argument("--stamp", action="store_true", help="Set the current commit's build version")
    mode.add_argument("--tag", help="Validate a release tag against main and stamp its build")
    args = parser.parse_args()
    commits = history()
    if args.plan:
        print(json.dumps(plan(commits, args.plan)))
    elif args.tag:
        if git("rev-parse", "HEAD") not in git("rev-list", "--first-parent", "origin/main").splitlines():
            raise SystemExit("Tag must point to a first-parent main commit")
        stamp(len(commits), args.tag)
    elif args.stamp or args.next:
        stamp(len(commits) + int(args.next))
    else:
        if not commits:
            raise SystemExit("No commit in this series yet. Use --next to prepare its first release.")
        print(version(len(commits)))


if __name__ == "__main__":
    main()
