"""Replay labeled synthetic OTLP cases through conversion, indexing and the MCP dispatcher."""

import argparse
import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine
from depvoyage.incidents import convert

DEFAULT = Path(__file__).resolve().parent / "incidents.json"


def attr(key, value):
    return {"key": key, "value": {"stringValue": value}}


def resource(service):
    return {"attributes": [attr("service.name", service), attr("deployment.environment.name", "test")]}


def build(trace, service, code, error, exception, variant="normal"):
    def span(i, who, failed, parent=None):
        item = dict(
            traceId=trace,
            spanId=f"{i:016x}",
            startTimeUnixNano=str(i * 10**9),
            status=dict(code=2 if failed else 1),
            attributes=[],
        )
        if parent:
            item["parentSpanId"] = f"{parent:016x}"
        return dict(resource=resource(who), scopeSpans=[dict(spans=[item])])

    root = span(1, "frontend", variant not in ("healthy", "unmarked"))
    child = span(2, service, variant != "healthy", 1 if variant != "orphan" else 77)
    attrs = child["scopeSpans"][0]["spans"][0]["attributes"]
    if code:
        attrs.append(dict(key="http.response.status_code", value=dict(intValue=str(code))))
    if error:
        attrs.append(attr("error.type", error))
    payload = dict(resourceSpans=[root, child])
    if variant == "parallel":
        payload["resourceSpans"].append(span(3, "second", True, 1))
    if exception:
        record = dict(
            traceId=trace,
            spanId=f"{2:016x}",
            timeUnixNano="2100000000",
            severityNumber=17,
            attributes=[attr("exception.type", exception)],
        )
        payload["resourceLogs"] = [
            dict(
                resource=resource(service if variant != "foreign" else "another"),
                scopeLogs=[dict(logRecords=[record])],
            )
        ]
    return payload


def benchmark(cases=DEFAULT):
    labels = json.loads(cases.read_text())
    if not labels or len({row[0] for row in labels}) != len(labels):
        raise ValueError("Expected distinct labeled cases")
    expected = {}
    records = []
    for i, (name, service, code, error, exception, status, cause, *variant) in enumerate(labels, 1):
        trace = f"{i:032x}"
        expected[trace] = (name, service, status, cause)
        records.extend(convert(build(trace, service, code, error, exception, *variant), "test"))
    failures = []
    scored = located = classified = abstained = 0
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(tmp)
        (root / "replay.incident.jsonl").write_text("".join(json.dumps(row) + "\n" for row in records))
        if engine.index(db, root)["errors"]:
            raise ValueError("Invalid replay data")
        for trace, (name, service, status, cause) in expected.items():
            msg = dict(
                jsonrpc="2.0",
                id=1,
                method="tools/call",
                params=dict(name="diagnose_incident", arguments=dict(trace=trace, environment="test")),
            )
            response = json.loads(engine.dispatch(db, msg)["result"]["content"][0]["text"])
            result = response["analysis"]
            site = result["primary_site"]
            passed = status == result["status"]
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
            else:
                passed = passed and site is None
                abstained += int(passed)
            if not passed:
                failures.append(name)
    return dict(
        total=len(labels),
        positive=scored,
        located=located,
        classified=classified,
        negative=len(labels) - scored,
        correct_abstentions=abstained,
        failures=failures,
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=DEFAULT)
    result = benchmark(parser.parse_args().cases)
    print(json.dumps(result))
    raise SystemExit(bool(result["failures"]))
