"""Cross-interface evidence metadata. Read only through the caller's visible tables."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any, TypedDict

from depvoyage import change_evidence
from depvoyage.relations import PROVENANCE


class Snapshot(TypedDict):
    generation: str | None
    indexed_at: str | None
    analyzed_at: str
    revisions: dict[str, str]
    revisions_truncated: bool
    working_tree: str
    baseline: dict[str, Any] | None
    limitations: list[str]


def quality(relation: str, target: str, *, stale: bool = False) -> str:
    if stale:
        return "Stale"
    if target.startswith("unresolved:"):
        return "Unresolved"
    origin = PROVENANCE.get(relation)
    if origin == "compiler":
        return "Compiler-resolved"
    if origin == "observed":
        return "Observed"
    if origin in {"declared", "contract", "configuration", "documented"}:
        return "Declared"
    return "Inferred"


def token(db: sqlite3.Connection) -> str | None:
    row = db.execute("SELECT value FROM metadata WHERE key='generation'").fetchone()
    return change_evidence.visible_generation(db, row[0] if row else None)


def verify(db: sqlite3.Connection, expected: str) -> None:
    if not expected or expected != token(db):
        raise ValueError("Index snapshot changed or unavailable. Restart from the first page.")


def snapshot(db: sqlite3.Connection, result: dict[str, Any]) -> Snapshot:
    metadata = dict(db.execute("SELECT key,value FROM metadata WHERE key IN ('refreshed_at','worktrees')"))
    revisions = {}
    # Managed filesystem checkouts carry a HEAD hint, never a proof of file contents.
    if not change_evidence.restricted(db):
        for tree in json.loads(metadata.get("worktrees", "{}")).values():
            active = tree.get("active")
            if active and (commit := tree["members"][active].get("commit")):
                revisions["" if active == "." else active + "/"] = commit
    for prefix, head in db.execute("SELECT prefix,head FROM revisions ORDER BY prefix"):
        if db.execute(
            "SELECT 1 FROM files WHERE path>=? AND path<? AND path NOT GLOB '@*' LIMIT 1",
            (prefix, prefix[:-1] + "0" if prefix else chr(0x10FFFF)),
        ).fetchone():
            revisions[prefix] = head
            if len(revisions) > 100:
                break
    analysis = (
        result.get("impact", result).get("analysis", {})
        if isinstance(result.get("impact", result), dict)
        else {}
    )
    gaps = list(result.get("gaps") or analysis.get("warnings", []))
    if result.get("truncated"):
        gaps.append("truncated")
    if result.get("unknown_nodes") and "unknown_start" not in gaps:
        gaps.append("unknown_start")
    if isinstance(result.get("parse_errors"), int) and result.get("parse_errors"):
        gaps.append("parse_errors")
    if result.get("search_incomplete"):
        gaps.extend(g for g in result["search_incomplete"] if g not in gaps)
    if not revisions:
        gaps.append("revisions_unavailable")
    generation = token(db)
    if not generation:
        gaps.append("refresh_for_generation")
    gaps.append("visible_index_only")
    return Snapshot(
        generation=generation,
        indexed_at=metadata.get("refreshed_at"),
        analyzed_at=datetime.now(timezone.utc).isoformat(),
        revisions=dict(sorted(revisions.items())[:100]),
        revisions_truncated=len(revisions) > 100,
        working_tree=analysis.get("working_tree", "unchecked"),
        baseline=result.get("comparison_baseline"),
        limitations=gaps,
    )


def annotate(db: sqlite3.Connection, result: dict[str, Any], budget: int | None = None) -> None:
    for key in ("evidence", "relationships", "potential_conflicts"):
        for row in result.get(key) or ():
            if isinstance(row, dict) and "relation" in row and isinstance(row.get("target"), str):
                row["quality"] = quality(row["relation"], row["target"])
    info = snapshot(db, result)
    result["snapshot_info"] = info
    if budget is not None:
        # Keep the 1.x byte ceiling, retaining decision counts even in a tiny response.
        if len(json.dumps(result)) > budget and info["revisions"]:
            info["revisions"] = {}
            info["revisions_truncated"] = True
        while len(json.dumps(result)) > budget and result["items"]:
            result["items"].pop()
            result["omitted"] += 1
        if len(json.dumps(result)) > budget:
            result["snapshot_info"] = {k: info.get(k) for k in ("generation", "analyzed_at", "working_tree")}
            result["scope"] = "Limited. Check index_status."
