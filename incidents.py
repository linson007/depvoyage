"""Offline, environment-scoped runtime evidence. Never ingest arbitrary span attributes or log bodies."""

import argparse
import json
import math
import re
from datetime import datetime
from pathlib import Path

from extractors import endpoint
from import_traces import strings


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
        if "parent" in row:
            base["parent"] = identifier(row["parent"], 16)
        if "url" in row:
            if not isinstance(row["url"], str) or endpoint(row["url"]) != "url:" + row["url"]:
                raise ValueError("Expected a canonical URL")
            base["url"] = row["url"]
        if type(row.get("error")) is not bool:
            raise ValueError("Missing span status")
        base["error"] = row["error"]
    elif kind in ("log", "metric", "kubernetes", "alert"):
        base["signal"] = label(row.get("signal"))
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
                        if item.get("kind") in (3, "SPAN_KIND_CLIENT"):
                            attributes = strings(item.get("attributes", []))
                            url = endpoint(attributes.get("url.full", attributes.get("http.url", "")))
                            if url:
                                row["url"] = url[4:]
                    else:
                        severity = int(item.get("severityNumber", 0))
                        if severity < 17:
                            continue
                        row.update(kind="log", at=int(item["timeUnixNano"]), signal=f"severity-{severity}")
                    yield normalize(row)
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
    return dict(
        evidence=facts,
        candidates=sorted(spans[s] for s in candidates),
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
    lines = [
        json.dumps(r, separators=(",", ":"))
        for r in convert(
            json.loads(args.export.read_text()), args.environment, args.service, args.metric, args.above
        )
    ]
    if not lines or any(len(line) > 400 for line in lines):
        parser.error("No matching signals or record exceeds 400 characters")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
