"""Advisory, read-only guidance shared by local review and scoped graph clients."""

from __future__ import annotations

import json
import sqlite3
import sys
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator, TypedDict


class Command(TypedDict):
    directory: str
    path: str
    command: str
    quality: str


class WarningAction(TypedDict):
    code: str
    action: str


ACTIONS = {
    "parse_errors": "Fix parse failures in affected files and refresh before counting callers.",
    "other_parse_errors": "Inspect parse failures elsewhere in the workspace for missing consumers.",
    "unresolved_calls": "Check unresolved targets against imports, aliases and runtime routes.",
    "compiler_gaps": "Rebuild with the project compiler and inspect unresolved call sites.",
    "selected_files_without_compiler": "Run a compiler-enabled build on the proposed revision.",
    "missing_owners": "Confirm reviewers for unowned components and update CODEOWNERS.",
    "working_tree_changed": "Refresh the workspace and rebuild this draft from the current files.",
    "unsupported_paths": "Review omitted Git paths manually, including configuration and generated code.",
    "baseline_unavailable": "Compare pinned Git revisions to recover the missing baseline.",
    "removed_contract": "Verify previous consumers against the base revision and check for a move.",
    "prior_evidence_truncated": "Inspect the base revision for additional callers.",
    "more_services": "Read the remaining impact pages using the same generation.",
    "more_base_services": "Inspect additional consumers in the base index.",
    "no_mapped_implementation": "Verify the requirement alias and map its capability to a visible contract.",
    "mapping_evidence_truncated": "Inspect the full business plan and narrow the capability.",
    "policy_limit": "Review fewer contracts at a time to see additional policy declarations.",
    "changes_truncated": "Split the selected paths and compare the remaining changes.",
    "check_sync_time": "Check the replica sync time and refresh the graph.",
    "check_publications": "Compare published repository revisions with the expected revisions.",
}


def guidance(gaps: Iterable[str]) -> list[WarningAction]:
    result: list[WarningAction] = []
    for code in dict.fromkeys(gaps):
        key = code.removeprefix("base_")
        action = ACTIONS.get(key)
        if not action:
            if key.startswith("policy_"):
                action = "Review the policy checks, conditions and dates with the affected partner."
            elif key.endswith("_limit"):
                action = "Narrow the selection and check omitted dependencies separately."
            else:
                action = "Inspect the cited evidence and verify missing relationships with the owner."
        result.append(
            WarningAction(code=code, action=("Base revision · " if code.startswith("base_") else "") + action)
        )
    return result


def runners(path: str, source: str) -> Iterator[str]:
    """Return only fixed commands. Never copy a script body or a user-defined name."""
    try:
        if path.endswith("package.json"):
            scripts = json.loads(source).get("scripts", {})
            for name in ("test", "test:unit", "test:integration"):
                script = scripts.get(name)
                if isinstance(script, str) and script.strip():
                    yield "npm test" if name == "test" else "npm run " + name
        else:
            if sys.version_info >= (3, 11):
                import tomllib
            else:
                import tomli as tomllib  # type: ignore[import-not-found]
            tool = tomllib.loads(source).get("tool", {})
            pytest = tool.get("pytest")
            if isinstance(pytest, dict) and (
                isinstance(pytest.get("ini_options"), dict) or pytest.get("testpaths")
            ):
                yield "python -m pytest"
            if isinstance(tool.get("tox"), dict):
                yield "python -m tox"
    except (ImportError, ValueError, AttributeError, TypeError):
        return


def commands(db: sqlite3.Connection, paths: Iterable[str]) -> Iterator[Command]:
    from depvoyage.dashboard_search import retained_source

    seen: set[str] = set()
    for path in paths:
        for name in ("package.json", "pyproject.toml"):
            folder = path.rpartition("/")[0]
            while True:
                candidate = (folder + "/" if folder else "") + name
                if candidate in seen:
                    break
                seen.add(candidate)
                row = db.execute("SELECT error FROM files WHERE path=?", (candidate,)).fetchone()
                if row:
                    if (
                        not row[0]
                        and db.execute("SELECT 1 FROM chunks WHERE path=?", (candidate,)).fetchone()
                    ):
                        for command in runners(candidate, retained_source(db, candidate)):
                            yield Command(
                                directory=folder or ".", path=candidate, command=command, quality="Declared"
                            )
                    break
                if not folder:
                    break
                folder = folder.rpartition("/")[0]


def applicability(body: str | None, conditions: Iterable[str]) -> dict[str, Any]:
    """A path match alone does not establish the intent or reachability of a change."""
    if not body:
        return {"applicability": "unverified"}
    rule = json.loads(body)
    required = rule.get("conditions", [])
    missing = sorted(set(required).difference(conditions))
    expires = rule.get("expires")
    expired = expires and expires < datetime.now(timezone.utc).date().isoformat()
    return dict(
        conditions=required,
        missing_conditions=missing,
        expires=expires,
        applicability="expired" if expired else "needs_conditions" if missing else "conditions_met",
    )


def mapping_suggestions(db: sqlite3.Connection, paths: list[str]) -> list[dict[str, Any]]:
    if not paths:
        return []
    marks = ",".join("?" for _ in paths)
    return [
        dict(path=path, line=line, digest=digest, target=target, relation="implements")
        for path, line, digest, target in db.execute(
            f"""
        SELECT DISTINCT path,line,digest,dst FROM edges AS contract JOIN files USING(path)
        WHERE path IN ({marks}) AND rel IN ('handles','publishes','defines_operation')
        AND NOT EXISTS (SELECT 1 FROM edges AS mapping WHERE mapping.dst=contract.dst
                        AND mapping.rel='implements' AND mapping.src GLOB 'capability:*')
        ORDER BY path,line,dst LIMIT 21""",
            paths,
        )
    ]
