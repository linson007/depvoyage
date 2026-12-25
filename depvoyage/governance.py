"""Operator-managed release plans and permission-scoped consumer attestations."""

import argparse
import json
import re
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from depvoyage import change_report, dashboard_views, engine, gateway, graph, json_util

STAGES = ("pending", "in progress", "blocked", "verified")


def stamp():
    return datetime.now(timezone.utc).isoformat()


def instant(text):
    if not isinstance(text, str):
        raise ValueError("Expected an ISO timestamp")
    value = datetime.fromisoformat(text.replace("Z", "+00:00"))
    if value.tzinfo is None:
        raise ValueError("Include the time zone")
    return value


def validate(plan):
    fields = {
        "version",
        "change",
        "base",
        "head",
        "environment",
        "max_sync_age_seconds",
        "paths",
        "repositories",
    }
    if not isinstance(plan, dict) or set(plan) != fields:
        raise ValueError("Invalid release fields")
    if type(plan["version"]) is not int or not 0 < plan["version"] < 2**53:
        raise ValueError("Choose a positive integer policy version")
    if (
        not all(
            isinstance(plan[k], str) and re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", plan[k])
            for k in ("base", "head")
        )
        or plan["base"] == plan["head"]
    ):
        raise ValueError("Expected distinct base and head commits")
    repos = plan["repositories"]
    if (
        not isinstance(repos, dict)
        or not repos
        or not isinstance(plan["change"], str)
        or plan["change"] not in repos
    ):
        raise ValueError("Register the changed repository")
    paths = plan["paths"]
    if (
        not isinstance(paths, list)
        or not 1 <= len(paths) <= 100
        or any(
            not isinstance(p, str)
            or len(p) > 512
            or not p.startswith(plan["change"] + "/")
            or any(part in ("", ".", "..") for part in p.split("/"))
            for p in paths
        )
    ):
        raise ValueError("Use indexed paths under the changed repository")
    for row in repos.values():
        if not isinstance(row, dict) or set(row) not in (
            {"revision", "domain", "owner", "reviewers"},
            {"revision", "domain", "owner", "reviewers", "observations"},
        ):
            raise ValueError("Invalid repository entry")
        if not all(
            isinstance(row[k], str) and row[k].strip() and len(row[k]) <= 128 for k in ("domain", "owner")
        ):
            raise ValueError("Register a domain and owner")
        if (
            not isinstance(row["reviewers"], list)
            or not row["reviewers"]
            or not all(
                isinstance(actor, str) and re.fullmatch("[0-9a-f]{64}", actor) for actor in row["reviewers"]
            )
        ):
            raise ValueError("Register reviewer caller IDs")
        observations = row.get("observations", [])
        if not isinstance(observations, list):
            raise ValueError("Expected an observation list")
        for obs in observations:
            if (
                not plan["environment"]
                or not isinstance(obs, dict)
                or set(obs) != {"artifact", "start", "end", "reference"}
                or not all(
                    isinstance(obs[k], str) and obs[k].strip() and len(obs[k]) <= 256
                    for k in ("artifact", "reference")
                )
                or instant(obs["start"]) >= instant(obs["end"])
            ):
                raise ValueError("Specify an environment, artifact, observation interval and reference")
    change_report.expectations(manifest(plan))
    if repos[plan["change"]]["revision"] != plan["head"]:
        raise ValueError("The changed repository must pin the proposed head")
    return plan


def manifest(plan):
    return json.dumps(
        dict(
            environment=plan["environment"],
            max_sync_age_seconds=plan["max_sync_age_seconds"],
            repositories={name: entry["revision"] for name, entry in plan["repositories"].items()},
        )
    )


@contextmanager
def store(path, *, create=False, write=False):
    if create:
        path.touch(mode=0o600, exist_ok=True)
    gateway.check_file(path.lstat(), private=True)
    mode = "rw" if write else "ro"
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=" + mode, uri=True, timeout=5)) as db, db:
        db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
        if create:
            db.execute(
                "CREATE TABLE IF NOT EXISTS plans(version INTEGER PRIMARY KEY, at TEXT, document TEXT)"
            )
            db.execute("""CREATE TABLE IF NOT EXISTS decisions(
                version INTEGER, repo TEXT, serial INTEGER, at TEXT, actor TEXT, stage TEXT, evidence TEXT, bundle TEXT,
                PRIMARY KEY(version,repo,serial))""")
        yield db


def current(db):
    row = db.execute("SELECT document FROM plans ORDER BY version DESC LIMIT 1").fetchone()
    if not row:
        raise ValueError("No registered release")
    return validate(json.loads(row[0], object_pairs_hook=json_util.unique))


def register(path, plan):
    validate(plan)
    with store(path, create=True, write=True) as db:
        if db.execute("SELECT coalesce(max(version),0) FROM plans").fetchone()[0] >= plan["version"]:
            raise ValueError("Increase the policy version")
        db.execute(
            "INSERT INTO plans VALUES(?,?,?)", (plan["version"], stamp(), json.dumps(plan, sort_keys=True))
        )


def history(db, version, name, limit=50):
    return [
        dict(serial=n, at=at, actor=actor, stage=stage, evidence=evidence, bundle=bundle)
        for n, at, actor, stage, evidence, bundle in db.execute(
            """SELECT serial,at,actor,stage,evidence,bundle FROM decisions WHERE version=? AND repo=?
                      ORDER BY serial DESC LIMIT ?""",
            (version, name, limit),
        )
    ]


@contextmanager
def snapshot(path, allowed=None):
    gateway.check_file(path.stat(), private=True)
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        started = time.monotonic()
        db.set_progress_handler(lambda: time.monotonic() - started > 30, 10000)
        graph.restrict(db, allowed)
        db.execute("BEGIN")
        engine.require_current_index(db)
        yield db


def bundles(db, plan):
    row = db.execute("SELECT value FROM metadata WHERE key='hub_manifest'").fetchone()
    if not row:
        raise ValueError("Missing publication provenance")
    records = json.loads(row[0], object_pairs_hook=json_util.unique)
    return {
        name: record[2]
        for name, record in records.items()
        if name in plan["repositories"]
        and isinstance(record, list)
        and len(record) == 3
        and record[1] == plan["repositories"][name]["revision"]
        and isinstance(record[2], str)
        and re.fullmatch("[a-f0-9]{64}", record[2])
    }


def evaluate(state, path, version, base, head, *, details=False):
    """Only the operator can evaluate the full registered domain. Never return individual findings to CI."""
    with store(state) as records, snapshot(path) as db:
        plan = current(records)
        if (version, base, head) != (plan["version"], plan["base"], plan["head"]):
            raise ValueError("Unexpected release")
        result = change_report.build(db, plan["paths"], manifest(plan))
        pub = result["publication"]
        gaps = set(result["gaps"])
        published = bundles(db, plan)
        pending = []
        registry = []
        for name, entry in plan["repositories"].items():
            latest = history(records, version, name, 1)
            if details:
                registry.append(
                    dict(
                        name=name,
                        domain=entry["domain"],
                        owner=entry["owner"],
                        stage=latest[0]["stage"] if latest else "pending",
                        at=latest[0]["at"] if latest else None,
                    )
                )
            if (
                not latest
                or latest[0]["stage"] != "verified"
                or not latest[0]["evidence"].strip()
                or name not in published
                or latest[0]["bundle"] != published[name]
                or latest[0]["actor"] not in entry["reviewers"]
            ):
                gaps.add("consumer_review")
                pending.append(name)
        if details:
            return {
                "decision": "hold" if gaps else "pass",
                "gaps": sorted(gaps),
                "pending": pending,
                "registry": registry,
                "version": version,
                "base": base,
                "head": head,
                "report": result,
            }
        return dict(
            version=version,
            base=base,
            head=head,
            environment=plan["environment"],
            sequence=pub["sequence"],
            synced=pub["synced"],
            decision="hold" if gaps else "pass",
        )


def status(state, path):
    with store(state) as db:
        plan = current(db)
    return evaluate(state, path, plan["version"], plan["base"], plan["head"], details=True)


def review(state, db, allowed, tools, actor, writable, action, args):
    plan = current(state)
    version = plan["version"]
    repos = {k: r for k, r in plan["repositories"].items() if k in allowed}
    if not repos or "impact_summary" not in tools:
        raise PermissionError
    graph.restrict(db, list(repos))
    db.execute("BEGIN")
    engine.require_current_index(db)
    summary = dashboard_views.freshness(db)
    if not summary["synced"] or summary["environment"] != plan["environment"]:
        raise ValueError("Wrong graph")
    if action == "baseline":
        return dict(
            version=version,
            environment=plan["environment"],
            repositories={name: r["revision"] for name, r in repos.items()},
        )
    if action == "export":
        if set(args) != {"paths"}:
            raise PermissionError
        report = change_report.build(db, args["paths"])
        report["product"] = "Enterprise · scoped"
        return {"markdown": change_report.markdown(report)}
    if action in ("search_code", "file_at", "impact_summary"):
        if action not in tools or (action == "impact_summary" and set(args) != {"paths"}):
            raise PermissionError
        if action == "search_code" and set(args) != {"query"}:
            raise PermissionError
        if action == "impact_summary":
            report = change_report.build(db, args["paths"])
            impact = report["impact"]
            for group in [{"evidence": impact["own_service_evidence"]}, *impact["groups"]]:
                for fact in group["evidence"]:
                    fact.pop("source", None)
                    fact.pop("target", None)
            return report
        return graph.run(db, action, **args)
    if action not in ("registry", "record"):
        raise PermissionError
    published = bundles(db, plan)
    indexed = {r["name"]: r for r in summary["repositories"]}
    rows = []
    for name, entry in repos.items():
        item = indexed.get(name, {})
        status = item.get("status", "missing")
        if status == "indexed" and item.get("revision") != entry["revision"]:
            status = "revision_mismatch"
        if status == "indexed" and name not in published:
            status = "missing_provenance"
        can_write = writable and actor in entry["reviewers"]
        if action == "record" and args.get("repo") == name:
            if not can_write or type(args.get("version")) is not int or args["version"] != version:
                raise PermissionError
            events = history(state, version, name, 1)
            serial = events[0]["serial"] if events else 0
            stage = args.get("stage")
            evidence = args.get("evidence")
            if (
                args.get("bundle") != published.get(name)
                or type(args.get("serial")) is not int
                or args["serial"] != serial
                or stage not in STAGES
                or not isinstance(evidence, str)
                or len(evidence) > 1000
                or (stage == "verified" and (not evidence.strip() or status != "indexed"))
            ):
                raise ValueError("Check current revision and evidence")
            state.execute(
                "INSERT INTO decisions VALUES(?,?,?,?,?,?,?,?)",
                (version, name, serial + 1, stamp(), actor, stage, evidence.strip(), published.get(name)),
            )
            return {"saved": True}
        events = history(state, version, name)
        for event in events:
            previous = event.pop("bundle")
            event["current"] = status == "indexed" and previous == published.get(name)
        rows.append(
            dict(
                name=name,
                domain=entry["domain"],
                owner=entry["owner"],
                revision=entry["revision"],
                actual=item.get("revision"),
                status=status,
                observations=entry.get("observations", []),
                write=can_write,
                bundle=published.get(name),
                history=events,
            )
        )
    if action == "record":
        raise PermissionError
    return dict(
        version=version,
        environment=plan["environment"],
        repositories=rows,
        paths=plan["paths"] if plan["change"] in repos else [],
        sync_status="current"
        if 0
        <= (datetime.now(timezone.utc) - instant(summary["synced"])).total_seconds()
        <= plan["max_sync_age_seconds"]
        else "check sync age",
        advisory=True,
        search="search_code" in tools,
        source="file_at" in tools,
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("register").add_argument("plan", type=Path)
    commands.add_parser("show")
    history_cmd = commands.add_parser("history")
    history_cmd.add_argument("repository")
    history_cmd.add_argument("--version", type=int, required=True)
    status = commands.add_parser("status")
    status.add_argument("--graph", type=Path, required=True)
    gate = commands.add_parser("gate")
    for flag, kind in (("graph", Path), ("version", int), ("base", str), ("head", str)):
        gate.add_argument("--" + flag, type=kind, required=True)
    args = parser.parse_args()
    try:
        if args.command == "register":
            plan = json.loads(json_util.read_artifact(args.plan), object_pairs_hook=json_util.unique)
            register(args.state, plan)
            result = {"registered": plan["version"]}
        elif args.command == "status":
            result = status(args.state, args.graph)
        elif args.command == "gate":
            result = evaluate(args.state, args.graph, args.version, args.base, args.head)
        else:
            with store(args.state) as db:
                result = (
                    current(db) if args.command == "show" else history(db, args.version, args.repository, -1)
                )
    except (OSError, sqlite3.Error, ValueError, KeyError, TypeError, RecursionError) as exc:
        if args.command != "gate":
            parser.error(str(exc))
        result = {"decision": "hold"}
    print(json.dumps(result, indent=2))
    return 2 if args.command in ("gate", "status") and result["decision"] == "hold" else 0


if __name__ == "__main__":
    raise SystemExit(main())
