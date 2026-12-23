"""Offline, environment-scoped runtime evidence. Never ingest arbitrary span attributes or log bodies."""

import argparse
import json
import math
import re
from datetime import datetime
from pathlib import Path

from depvoyage import root_cause
from depvoyage.extractors import endpoint
from depvoyage.import_traces import strings


HTTP_METHODS = frozenset("GET HEAD POST PUT DELETE PATCH OPTIONS TRACE CONNECT".split())


def identifier(value, length):
    if (
        not isinstance(value, str)
        or not re.fullmatch(f"[a-fA-F0-9]{{{length}}}", value)
        or not int(value, 16)
    ):
        raise ValueError("Invalid trace or span identifier")
    return value.lower()


def label(value):
    if not isinstance(value, str) or not re.fullmatch(r"[\w./:-]{1,128}", value):
        raise ValueError("Invalid service, environment or signal label")
    return value


def valid_frame(path):
    return (
        isinstance(path, str)
        and len(path) <= 180
        and re.fullmatch(r"[\w.-]+(?:/[\w.-]+)*\.(?:py|go|java|ts)", path)
        and not set(path.split("/")).intersection({".", ".."})
    )


def frame(attributes):
    """Keep only explicit relative locations or the innermost relative Python frame."""
    values = strings(attributes)
    path = values.get("code.file.path", values.get("code.filepath"))
    if valid_frame(path):
        for attr in attributes:
            if attr.get("key") in ("code.line.number", "code.lineno"):
                line = str(attr.get("value", {}).get("intValue", ""))
                if re.fullmatch("[1-9][0-9]{0,8}", line):
                    return {"file": path, "line": int(line)}
    stack = values.get("exception.stacktrace", "")
    for line in reversed(stack[-8192:].splitlines()):
        match = re.match(r'\s*File "([^"]+)", line ([1-9][0-9]{0,8})\b', line)
        if match and valid_frame(match[1]):
            return {"file": match[1], "line": int(match[2])}
    return {}


def normalize(row):
    if not isinstance(row, dict):
        raise ValueError("Expected an incident record")
    kind = row.get("kind")
    nano = row.get("at")
    if type(nano) is not int or not 0 < nano < 2**63:
        raise ValueError("Expected positive Unix nanoseconds")
    base = dict(
        kind=kind, environment=label(row.get("environment")), service=label(row.get("service")), at=nano
    )
    if "trace" in row or kind == "span":
        base["trace"] = identifier(row.get("trace"), 32)
    if kind == "span":
        base["span"] = identifier(row.get("span"), 16)
        if "revision" in row:
            if not isinstance(row["revision"], str) or not re.fullmatch(
                r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?", row["revision"]
            ):
                raise ValueError("Expected full Git revision")
            base["revision"] = row["revision"].lower()
        if "frame" in row:
            loc = row["frame"]
            if (
                not isinstance(loc, dict)
                or set(loc) != {"file", "line"}
                or not valid_frame(loc["file"])
                or type(loc["line"]) is not int
                or not 1 <= loc["line"] <= 999999999
            ):
                raise ValueError("Invalid source frame")
            base["frame"] = loc
        if "parent" in row:
            base["parent"] = identifier(row["parent"], 16)
        if "url" in row:
            if not isinstance(row["url"], str) or endpoint(row["url"]) != "url:" + row["url"]:
                raise ValueError("Expected a canonical URL")
            base["url"] = row["url"]
        if type(row.get("error")) is not bool:
            raise ValueError("Missing span status")
        base["error"] = row["error"]
        if "method" in row:
            if "url" not in base or not isinstance(row["method"], str) or row["method"] not in HTTP_METHODS:
                raise ValueError("Expected an HTTP method and canonical URL")
            base["method"] = row["method"]
            if "resend" in row:
                if type(row["resend"]) is not int or not 0 <= row["resend"] <= 999:
                    raise ValueError("Expected bounded HTTP resend count")
                base["resend"] = row["resend"]
            if "end" in row:
                if type(row["end"]) is not int or not nano <= row["end"] < 2**63:
                    raise ValueError("Invalid client span end")
                base["end"] = row["end"]
            if "ok" in row:
                if row["ok"] is not True or base["error"]:
                    raise ValueError("Invalid explicit success status")
                base["ok"] = True
        if "failure" in row:
            failure = label(row["failure"])
            if failure not in root_cause.TYPES:
                raise ValueError("Unknown failure class")
            base["failure"] = failure
        if "http_status" in row:
            status = row["http_status"]
            if type(status) is not int or not 400 <= status <= 599:
                raise ValueError("Expected HTTP error status")
            base["http_status"] = status
    elif kind in ("log", "metric", "kubernetes", "alert"):
        base["signal"] = label(row.get("signal"))
        if kind == "log" and "span" in row:
            if "trace" not in base:
                raise ValueError("Span-linked logs need a trace")
            base["span"] = identifier(row["span"], 16)
    else:
        raise ValueError("Invalid incident kind")
    if set(row) != set(base):
        raise ValueError("Unexpected incident field")
    return base


def records(source):
    for i, line in enumerate(source.split("\n"), 1):
        if line.strip():
            if len(line) > 400:
                raise ValueError("Incident exceeds excerpt limit")
            r = normalize(json.loads(line))
            yield (i, r["environment"], r.get("trace"), r["service"], r["at"], json.dumps(r))


def client_attempt(row, item, attributes):
    """Keep only bounded HTTP retry evidence from an OTLP client span."""
    method = attributes.get("http.request.method", attributes.get("http.method"))
    if method in HTTP_METHODS:
        extra = {"method": method}
        if item.get("status", {}).get("code") in (1, "STATUS_CODE_OK"):
            extra["ok"] = True
        end = str(item.get("endTimeUnixNano", ""))
        if re.fullmatch("[0-9]{1,19}", end) and row["at"] <= int(end) < 2**63:
            extra["end"] = int(end)
        for attr in item.get("attributes", []):
            if attr.get("key") == "http.request.resend_count":
                value = str(attr.get("value", {}).get("intValue", ""))
                if re.fullmatch("[0-9]{1,3}", value):
                    extra["resend"] = int(value)
        # Preserve the original evidence when optional details exceed the cap.
        if len(json.dumps({**row, **extra}, separators=(",", ":"))) <= 400:
            row.update(extra)


def convert(payload, environment, service=None, metric=None, above=None):
    """Accept OTLP spans, error logs, firing Alertmanager alerts and Kubernetes Warning lists."""
    for key, scopes, items in (
        ("resourceSpans", "scopeSpans", "spans"),
        ("resourceLogs", "scopeLogs", "logRecords"),
    ):
        for resource in payload.get(key, []):
            attrs = strings(resource["resource"].get("attributes", []))
            if attrs.get("deployment.environment.name", attrs.get("deployment.environment")) != environment:
                continue
            for scope in resource.get(scopes, []):
                for item in scope.get(items, []):
                    row = dict(environment=environment, service=attrs["service.name"])
                    if item.get("traceId"):
                        row["trace"] = item["traceId"]
                    if key == "resourceSpans":
                        row.update(
                            kind="span",
                            at=int(item["startTimeUnixNano"]),
                            span=item["spanId"],
                            error=item.get("status", {}).get("code") in (2, "STATUS_CODE_ERROR"),
                        )
                        if item.get("parentSpanId"):
                            row["parent"] = item["parentSpanId"]
                        attributes = strings(item.get("attributes", []))
                        if re.fullmatch(
                            r"[a-fA-F0-9]{40}(?:[a-fA-F0-9]{24})?", attrs.get("service.version", "")
                        ):
                            row["revision"] = attrs["service.version"]
                        location = frame(item.get("attributes", []))
                        for event in item.get("events", []):
                            if event.get("name") == "exception":
                                location = frame(event.get("attributes", [])) or location
                        if location:
                            row["frame"] = location
                        failure = root_cause.mechanism(attributes.get("error.type"))
                        if failure:
                            row["failure"] = failure
                        for attr in item.get("attributes", []):
                            if attr.get("key") in ("http.response.status_code", "http.status_code"):
                                value = attr.get("value", {})
                                code = str(value.get("intValue", value.get("stringValue", "")))
                                if re.fullmatch("[45][0-9]{2}", code):
                                    row["http_status"] = int(code)
                        if item.get("kind") in (3, "SPAN_KIND_CLIENT"):
                            url = endpoint(attributes.get("url.full", attributes.get("http.url", "")))
                            if url:
                                row["url"] = url[4:]
                                client_attempt(row, item, attributes)
                    else:
                        severity = int(item.get("severityNumber", 0))
                        if severity < 17:
                            continue
                        attrs_log = strings(item.get("attributes", []))
                        failure = root_cause.mechanism(attrs_log.get("exception.type"))
                        row.update(
                            kind="log", at=int(item["timeUnixNano"]), signal=failure or f"severity-{severity}"
                        )
                        if item.get("spanId") and "trace" in row:
                            row["span"] = item["spanId"]
                    yield normalize(row)
                    if key == "resourceSpans":
                        for event in item.get("events", []):
                            if event.get("name") != "exception":
                                continue
                            failure = root_cause.mechanism(
                                strings(event.get("attributes", [])).get("exception.type")
                            )
                            if failure:
                                yield normalize(
                                    dict(
                                        kind="log",
                                        environment=environment,
                                        service=row["service"],
                                        trace=row["trace"],
                                        span=row["span"],
                                        at=int(event.get("timeUnixNano", row["at"])),
                                        signal=failure,
                                    )
                                )
    if metric is not None:
        if above is None or not math.isfinite(above):
            raise ValueError("Metric threshold must be finite")
        for resource in payload.get("resourceMetrics", []):
            attrs = strings(resource["resource"].get("attributes", []))
            if attrs.get("deployment.environment.name", attrs.get("deployment.environment")) != environment:
                continue
            for scope in resource.get("scopeMetrics", []):
                for item in scope.get("metrics", []):
                    if item.get("name") != metric:
                        continue
                    for point in item.get("gauge", {}).get("dataPoints", []):
                        value = float(point.get("asDouble", point.get("asInt")))
                        if math.isfinite(value) and value > above:
                            yield normalize(
                                dict(
                                    kind="metric",
                                    environment=environment,
                                    service=attrs["service.name"],
                                    signal=metric,
                                    at=int(point["timeUnixNano"]),
                                )
                            )
    for alert in payload.get("alerts", []):
        tags = alert["labels"]
        if alert["status"] == "firing" and tags.get("environment") == environment:
            yield normalize(
                dict(
                    kind="alert",
                    environment=environment,
                    service=tags["service"],
                    signal=tags["alertname"],
                    at=timestamp(alert["startsAt"]),
                )
            )
    if payload.get("kind") == "EventList":
        for item in payload["items"]:
            if item.get("type") == "Warning":
                yield normalize(
                    dict(
                        kind="kubernetes",
                        environment=environment,
                        service=service,
                        signal=item["reason"],
                        at=timestamp(item.get("eventTime") or item["lastTimestamp"]),
                    )
                )


def timestamp(value):
    dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if dt.tzinfo is None:
        raise ValueError("Expected timezone")
    return int(dt.timestamp() * 10**9)


def diagnose_incident(db, trace, environment, window=60):
    """Find failed spans with no failed descendant. Missing telemetry never proves success."""
    trace = identifier(trace, 32)
    label(environment)

    def select(where, params, limit):
        return db.execute(
            f"""SELECT path,line,digest,body FROM incidents JOIN files USING(path)
                          WHERE environment=? AND {where} ORDER BY at,path,line LIMIT ?""",
            (environment, *params, limit),
        ).fetchall()

    def evidence(rows):
        return [dict(path=p, line=l, digest=d, **json.loads(body)) for p, l, d, body in rows]

    rows = select("trace=?", (trace,), 201)
    facts = evidence(rows[:200])
    spans = {}
    for i, r in enumerate(facts):
        if r["kind"] == "span":
            if r["span"] in spans:
                raise ValueError("Duplicate span id in visible trace")
            spans[r["span"]] = i
    if not spans:
        raise ValueError("No visible spans in this environment and trace")
    missing = []
    failed = {s for s, i in spans.items() if facts[i]["error"]}
    candidates = failed.copy()
    for s, i in spans.items():
        parent = facts[i].get("parent")
        visited = {s}
        if parent and parent not in spans:
            missing.append(i)
        while parent in spans:
            if parent in visited:
                raise ValueError("Cyclic span ancestry")
            visited.add(parent)
            if s in failed:
                candidates.discard(parent)
            parent = facts[spans[parent]].get("parent")
    truncated = len(rows) > 200
    # Bound each service window around the visible spans. Never borrow another trace's logs.
    times = {}
    for i in spans.values():
        r = facts[i]
        times.setdefault(r["service"], []).append(r["at"])
    radius = window * 10**9
    for service, stamps in sorted(times.items()):
        extra = select(
            "trace IS NULL AND service=? AND at BETWEEN ? AND ?",
            (service, max(0, min(stamps) - radius), min(2**63 - 1, max(stamps) + radius)),
            21,
        )
        size = min(20, 250 - len(facts))
        truncated |= len(extra) > size
        facts.extend(evidence(extra[:size]))
        if len(facts) >= 250:
            truncated = True
            break
    links = []
    for url in sorted({r["url"] for r in facts if "url" in r}):
        matches = db.execute(
            """SELECT path,line,digest,src,rel FROM edges JOIN files USING(path)
                                WHERE dst=? AND rel GLOB 'calls_*' ORDER BY path,line,src,rel LIMIT 11""",
            ("url:" + url,),
        ).fetchall()
        truncated |= len(matches) > 10
        links.append(
            dict(
                url=url,
                status="endpoint_match" if matches else "runtime_only",
                callers=[
                    dict(path=p, line=l, digest=d, source=s, relation=r) for p, l, d, s, r in matches[:10]
                ],
            )
        )
    sites = sorted(spans[s] for s in candidates)
    return dict(
        analysis=root_cause.explain(db, facts, sites, links, missing, truncated),
        evidence=facts,
        candidates=sites,
        missing_parents=missing,
        truncated=truncated,
        reconciliation=links,
        scope="Candidate failure sites only. Service-window signals and exact URL matches do not prove causation or caller identity.",
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--environment", required=True)
    parser.add_argument("--service", help="Explicit mapping for single-service Kubernetes EventList")
    parser.add_argument("--metric", help="OTLP gauge name")
    parser.add_argument("--above", type=float, help="Gauge threshold")
    args = parser.parse_args()
    if (args.metric is None) != (args.above is None):
        parser.error("Pair --metric and --above")
    from depvoyage.json_util import read_artifact

    try:
        lines = [
            json.dumps(r, separators=(",", ":"))
            for r in convert(
                json.loads(read_artifact(args.export)),
                args.environment,
                args.service,
                args.metric,
                args.above,
            )
        ]
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        parser.error(
            f"Invalid telemetry export ({type(exc).__name__}). Check required fields and batch size."
        )
    if not lines or any(len(line) > 400 for line in lines):
        parser.error("No matching signals or record exceeds 400 characters")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
