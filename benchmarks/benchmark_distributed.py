"""Exercise HTTP resends and independent failure branches on loopback with manual OTLP instrumentation."""

import json
import sqlite3
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack, closing
from http.client import HTTPConnection
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.benchmark_incidents import attr, resource
from depvoyage import engine, incidents


class Partner(BaseHTTPRequestHandler):
    def do_POST(self):
        # The handlers receive no credentials or request bodies.
        self.send_response(self.server.codes.pop(0))
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


def partner(stack, codes):
    server = stack.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Partner))
    server.codes = list(codes)
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    stack.callback(thread.join)
    stack.callback(server.shutdown)
    return server.server_port


def span(trace, number, parent, at, status, attributes, client=False):
    item = {
        "traceId": trace,
        "spanId": f"{number:016x}",
        "startTimeUnixNano": str(at),
        "endTimeUnixNano": str(time.time_ns()),
        "status": {"code": 2 if status >= 400 else 1},
        "attributes": attributes,
        "kind": 3 if client else 2,
    }
    if parent:
        item["parentSpanId"] = f"{parent:016x}"
    return item


def branch(trace, name, port, count, first):
    events = []
    for attempt in range(count):
        number = first + 2 * attempt
        start = time.time_ns()
        with closing(HTTPConnection("127.0.0.1", port, timeout=3)) as conn:
            conn.request("POST", "/release")
            response = conn.getresponse()
            response.read()
            status = response.status
        attrs = [{"key": "http.response.status_code", "value": {"intValue": str(status)}}]
        # The client request was real. Its remote span is a synthetic fixture.
        remote = span(trace, number + 1, number, start, status, attrs)
        request = [
            *attrs,
            attr("http.request.method", "POST"),
            attr("url.full", f"http://127.0.0.1:{port}/release"),
        ]
        if attempt:
            request.append({"key": "http.request.resend_count", "value": {"intValue": str(attempt)}})
        client = span(trace, number, 1, start, status, request, True)
        events.extend([("checkout", client), (name, remote)])
    return status, events


def capture(trace, plans):
    with ExitStack() as stack, ThreadPoolExecutor(max_workers=len(plans)) as pool:
        ports = [partner(stack, codes) for codes in plans.values()]
        start = time.time_ns()
        futures = [
            pool.submit(branch, trace, name, port, len(plans[name]), i * 10 + 2)
            for i, (name, port) in enumerate(zip(plans, ports))
        ]
        results = [future.result() for future in futures]
        status = max(code for code, _ in results)
        events = [("checkout", span(trace, 1, None, start, status, []))]
        for _, batch in results:
            events.extend(batch)
        return {
            "resourceSpans": [
                {"resource": resource(name), "scopeSpans": [{"spans": [item]}]}
                for name, item in reversed(events)
            ]
        }


def diagnose(payload, trace):
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(tmp)
        records = incidents.convert(payload, "test")
        (root / "capture.incident.jsonl").write_text(
            "".join(json.dumps(r, separators=(",", ":")) + "\n" for r in records)
        )
        if engine.index(db, root)["errors"]:
            raise ValueError("Invalid trace")
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "diagnose_incident", "arguments": {"trace": trace, "environment": "test"}},
        }
        return json.loads(engine.dispatch(db, request)["result"]["content"][0]["text"])


def run():
    cases = {
        "recovered": ({"warehouse": [504, 200]}, "inconclusive", ["subsequent_success"], 0, ["timeout"]),
        "exhausted": (
            {"warehouse": [504, 504]},
            "multiple_candidates",
            ["repeated_failure"],
            1,
            ["timeout", "timeout"],
        ),
        "fanout": (
            {"warehouse": [504], "carrier": [403]},
            "multiple_candidates",
            [],
            1,
            ["authorization", "timeout"],
        ),
        "single": ({"warehouse": [504], "carrier": [200]}, "likely", [], 0, ["timeout"]),
        "healthy": ({"warehouse": [200], "carrier": [200]}, "no_observed_failure", [], 0, []),
    }
    report = {}
    for i, (name, (plans, status, attempts, forks, causes)) in enumerate(cases.items(), 1):
        trace = f"{i:032x}"
        analysis = diagnose(capture(trace, plans), trace)["analysis"]
        found = [item["outcome"] for item in analysis["http_resends"]]
        reasons = sorted(f["cause"] for f in analysis["findings"])
        if (
            analysis["status"] != status
            or attempts != found
            or forks != len(analysis["failure_branches"])
            or reasons != causes
            or (analysis["primary_site"] is not None) != (status == "likely")
        ):
            raise ValueError(f"Unexpected result for {name}: {analysis}")
        report[name] = {"status": status, "resends": found, "forks": forks, "causes": reasons}
    return report


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
