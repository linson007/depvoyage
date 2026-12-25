"""Check documentation review for a staged change or a CI comparison."""

import argparse
import re
import subprocess


def git(*args):
    return subprocess.check_output(["git", *args], text=True)


def check(paths, reason=""):
    application = any(
        path.startswith(("depvoyage/", "deploy/", "requirements/"))
        or path in {"engine.py", "gateway.py", "pyproject.toml", "MANIFEST.in"}
        for path in paths
    )
    guides = any(
        path in {"README.md", "GATEWAY.md", "SECURITY.md", "setup.md", "CHANGELOG.md", "CONTRIBUTING.md"}
        or (path.startswith("architecture/") and path.endswith(".md"))
        for path in paths
    )
    if application and not guides and not reason.strip():
        raise SystemExit(
            "Application changes need a documentation review. Update the affected guide or changelog. "
            "For internal changes, explain why docs and the site are unaffected in a Docs-impact: commit trailer."
        )
    if application and not guides:
        print("Documentation review:", reason)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", help="Compare a CI checkout with this previous commit")
    parser.add_argument("--reason", help="Preview the Docs-impact trailer before committing")
    args = parser.parse_args()
    if args.base:
        if set(args.base) == {"0"}:
            # The first push of a new branch has no previous ref.
            return
        comparison = [args.base, "HEAD"]
        reason = git("log", "--format=%(trailers:key=Docs-impact,valueonly)", args.base + "..HEAD")
    else:
        comparison = ["--cached"]
        reason = args.reason or ""
    paths = set(git("diff", *comparison, "--name-only", "--no-renames", "-z").split("\0"))
    # Release metadata alone should not turn a typo fix into an application change.
    for path, key in (
        ("depvoyage/__init__.py", "__version__ = "),
        ("deploy/helm/depvoyage/Chart.yaml", "appVersion: "),
    ):
        if path in paths:
            patch = git("diff", *comparison, "--unified=0", "--", path)
            edits = [
                s
                for s in patch.splitlines()
                if s.startswith(("+", "-")) and not s.startswith(("+++ ", "--- "))
            ]
            if len(edits) == 2 and all(re.fullmatch(rf'[+-]{key}"\d+\.\d+\.\d+"', s) for s in edits):
                paths.remove(path)
    check(paths, reason.strip())


if __name__ == "__main__":
    main()
