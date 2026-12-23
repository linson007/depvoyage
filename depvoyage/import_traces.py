"""Convert an OTLP JSON export into a minimal DepVoyage observation manifest."""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from depvoyage.extractors import HTTP_METHODS, endpoint


def strings(attributes):
    return {
        item["key"]: item["value"]["stringValue"]
        for item in attributes
        if isinstance(item["value"].get("stringValue"), str)
    }


def observations(export, environment, *, strict=False):
    """Keep only the latest observation per caller, method and destination."""
    latest = {}
    for resource in export["resourceSpans"]:
        attrs = strings(resource["resource"].get("attributes", []))
        service = attrs.get("service.name")
        env = attrs.get("deployment.environment.name", attrs.get("deployment.environment"))
        if not service or ((strict or env) and env != environment):
            continue
        for scope in resource.get("scopeSpans", []):
            for span in scope.get("spans", []):
                if span.get("kind") not in (3, "SPAN_KIND_CLIENT"):
                    continue
                attributes = strings(span.get("attributes", []))
                target = endpoint(attributes.get("url.full", attributes.get("http.url", "")))
                if not target:
                    continue
                method = attributes.get("http.request.method", attributes.get("http.method", "")).upper()
                key = ("service:" + service, target, method if method in HTTP_METHODS else "")
                latest[key] = max(latest.get(key, 0), int(span["startTimeUnixNano"]))
    for (src, dst, method), timestamp in sorted(latest.items()):
        if timestamp <= 0 or not re.fullmatch(r"service:[\w./-]+", src):
            raise ValueError("Invalid timestamp or service identifier")
        observed = datetime.fromtimestamp(timestamp // 10**9, timezone.utc)
        row = {
            "source": src,
            "relation": "observed_call",
            "target": dst,
            "environment": environment,
            "observed_at": observed.isoformat(),
        }
        if method:
            row["method"] = method
        if len(json.dumps(row)) > 400:
            raise ValueError("Observation is too long for the manifest")
        yield row


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("export", type=Path)
    parser.add_argument("--environment", required=True)
    args = parser.parse_args()
    from depvoyage.json_util import read_artifact

    try:
        rows = list(observations(json.loads(read_artifact(args.export)), args.environment))
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        parser.error(
            f"Invalid telemetry export ({type(exc).__name__}). Check required fields and batch size."
        )
    if not rows:
        sys.exit("No matching HTTP client spans")
    for item in rows:
        print(json.dumps(item))
