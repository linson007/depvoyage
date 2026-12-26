"""Replay labeled synthetic OTLP cases through conversion, indexing and the MCP dispatcher."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, graph, views
from depvoyage.incidents import convert, identifier
from depvoyage.publish_index import reader

DEFAULT = Path(__file__).resolve().parent / "incidents.json"


def attr(key, value):
    return {"key": key, "value": {"stringValue": value}}


def resource(service):
    return {"attributes": [attr("service.name", service), attr("deployment.environment.name", "test")]}


def build(trace, service, code, error, exception, variant="normal"):
    def span(i, who, failed, parent=None):
        item = {
            "traceId": trace,
            "spanId": f"{i:016x}",
            "startTimeUnixNano": str(i * 10**9),
            "status": {"code": 2 if failed else 1},
            "attributes": [],
        }
        if parent:
            item["parentSpanId"] = f"{parent:016x}"
        return {"resource": resource(who), "scopeSpans": [{"spans": [item]}]}

    root = span(1, "frontend", variant not in ("healthy", "unmarked"))
    child = span(2, service, variant != "healthy", 1 if variant != "orphan" else 77)
    attrs = child["scopeSpans"][0]["spans"][0]["attributes"]
    if code:
        attrs.append({"key": "http.response.status_code", "value": {"intValue": str(code)}})
    if error:
        attrs.append(attr("error.type", error))
    payload = {"resourceSpans": [root, child]}
    if variant == "parallel":
        payload["resourceSpans"].append(span(3, "second", True, 1))
    if exception:
        record = {
            "traceId": trace,
            "spanId": f"{2:016x}",
            "timeUnixNano": "2100000000",
            "severityNumber": 17,
            "attributes": [attr("exception.type", exception)],
        }
        payload["resourceLogs"] = [
            {
                "resource": resource(service if variant != "foreign" else "another"),
                "scopeLogs": [{"logRecords": [record]}],
            }
        ]
    return payload


def benchmark(cases=DEFAULT, *, paired_quiet=False):
    labels = json.loads(cases.read_text())
    if not labels or len({row[0] for row in labels}) != len(labels):
        raise ValueError("Expected distinct labeled cases")
    expected = {}
    records = []
    for i, (name, service, code, error, exception, status, cause, *variant) in enumerate(labels, 1):
        trace = f"{i:032x}"
        expected["test", trace] = (name, service, status, cause)
        records.extend(convert(build(trace, service, code, error, exception, *variant), "test"))
        if paired_quiet and cause:
            quiet = f"{i + len(labels):032x}"
            expected["test", quiet] = (name + "-quiet", service, "no_observed_failure", None)
            records.extend(convert(build(quiet, service, None, None, None, "healthy"), "test"))
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(tmp)
        (root / "replay.incident.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records))
        if engine.index(db, root)["errors"]:
            raise ValueError("Invalid replay data")
        return score(db, expected)


def validate_pairs(labels):
    """One confirmed cause and one distinct quiet trace on the same service and deployment."""
    pairs = {}
    for row in labels:
        if not isinstance(row.get("pair"), str) or not row["pair"].strip() or not row.get("service"):
            raise ValueError("Specify a pair ID and service on incidents and controls")
        pairs.setdefault(row["pair"], []).append(row)
    for rows in pairs.values():
        if (
            len(rows) != 2
            or len({(r["environment"], r["service"], r.get("view"), r.get("prefix")) for r in rows}) != 1
            or len({identifier(r["trace"], 32) for r in rows}) != 2
            or sum(bool(r["cause"]) for r in rows) != 1
            or not all(r["status"] == ("likely" if r["cause"] else "no_observed_failure") for r in rows)
        ):
            raise ValueError("Pair one confirmed incident with a quiet trace on the same service and view")


def replay(db, labels, *, paired_quiet=False):
    engine.require_current_index(db)
    if paired_quiet:
        validate_pairs(labels)
    expected = {
        (r["environment"], identifier(r["trace"], 32)): (r["id"], r.get("service"), r["status"], r["cause"])
        for r in labels
    }
    if not labels or len(expected) != len(labels) or len({r["id"] for r in labels}) != len(labels):
        raise ValueError("Use distinct incident IDs and environment/trace pairs")
    db.execute("BEGIN")
    if paired_quiet:
        versions = {}
        for row in labels:
            version = views.trace_version(
                db, row["service"], identifier(row["trace"], 32), row["environment"]
            )
            if not version or version != versions.setdefault(row["pair"], version):
                raise ValueError("Expected the same visible service revision in both traces")
    return score(db, expected)


def deployed(catalog, labels, allow=None, *, paired_quiet=False):
    """Replay a controlled cohort across pinned views. Include quiet controls in each view."""
    if paired_quiet:
        validate_pairs(labels)
    groups = {}
    if (
        not labels
        or len({row["id"] for row in labels}) != len(labels)
        or len({(r["environment"], identifier(r["trace"], 32)) for r in labels}) != len(labels)
    ):
        raise ValueError("Need distinct incident and control labels")
    for row in labels:
        if not row.get("view"):
            raise ValueError("Specify a named view for each case")
        groups.setdefault(row["view"], []).append(row)
    reports = {}
    for name, cases in groups.items():
        if {bool(r["cause"]) for r in cases} != {False, True}:
            raise ValueError("Include confirmed causes and quiet controls per view")
        path, pins, _ = views.select(catalog, name, None, None, None, allow)
        with closing(reader(path)) as db:
            graph.restrict(db, allow)
            engine.require_current_index(db)
            db.execute("BEGIN")
            views.verify(db, pins)
            for row in cases:
                if row["cause"] or paired_quiet:
                    version = views.trace_version(
                        db, row["service"], identifier(row["trace"], 32), row["environment"]
                    )
                    if not version or version != pins.get(row["prefix"]):
                        raise ValueError("Cause service version does not match labeled checkout")
                elif row["status"] != "no_observed_failure":
                    raise ValueError("Expected a quiet control")
            reports[name] = score(
                db,
                {
                    (r["environment"], r["trace"]): (r["id"], r.get("service"), r["status"], r["cause"])
                    for r in cases
                },
            )
    return {"views": reports, "failures": [key for report in reports.values() for key in report["failures"]]}


def score(db, expected):
    failures = []
    scored = located = classified = abstained = 0
    quiet = alarms = predictions = correct_diagnoses = 0
    for (environment, trace), (name, service, status, cause) in expected.items():
        msg = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "diagnose_incident",
                "arguments": {"trace": trace, "environment": environment},
            },
        }
        reply = engine.dispatch(db, msg)["result"]
        if reply.get("isError"):
            raise ValueError("Incident case unavailable: " + name)
        response = json.loads(reply["content"][0]["text"])
        result = response["analysis"]
        site = result["primary_site"]
        passed = status == result["status"]
        predictions += int(site is not None)
        if cause:
            scored += 1
            correct = site is not None and response["evidence"][site]["service"] == service
            detected = any(
                f["site"] == site and f["cause"] == cause and f["support"].get(cause)
                for f in result["findings"]
            )
            located += int(correct)
            classified += int(bool(detected))
            passed = passed and correct and detected
            correct_diagnoses += int(bool(passed))
        else:
            passed = passed and site is None
            abstained += int(passed)
            if status == "no_observed_failure":
                quiet += 1
                alarms += int(site is not None)
        if not passed:
            failures.append(name)
    return {
        "total": len(expected),
        "positive": scored,
        "located": located,
        "classified": classified,
        "negative": len(expected) - scored,
        "correct_abstentions": abstained,
        "correct_diagnoses": correct_diagnoses,
        "primary_predictions": predictions,
        "precision": correct_diagnoses / predictions if predictions else None,
        "recall": correct_diagnoses / scored if scored else None,
        "quiet_false_alarms": {"hits": alarms, "total": quiet},
        "failures": failures,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT)
    source = parser.add_mutually_exclusive_group()
    source.add_argument("--db", type=Path)
    source.add_argument("--views", type=Path)
    parser.add_argument("--allow", action="append")
    parser.add_argument(
        "--paired-quiet", action="store_true", help="Match incidents and healthy controls by service and view"
    )
    args = parser.parse_args()
    if args.views:
        if args.cases == DEFAULT:
            parser.error("Supply independent pinned cases")
        result = deployed(
            args.views, json.loads(args.cases.read_bytes()), args.allow, paired_quiet=args.paired_quiet
        )
    elif args.db:
        if args.cases == DEFAULT:
            parser.error("Provide independent labels via --cases")
        with closing(reader(args.db)) as db:
            graph.restrict(db, args.allow)
            result = replay(db, json.loads(args.cases.read_bytes()), paired_quiet=args.paired_quiet)
    else:
        if args.allow:
            parser.error("--allow requires --db")
        result = benchmark(args.cases, paired_quiet=args.paired_quiet)
    print(json.dumps(result))
    raise SystemExit(bool(result["failures"]))
