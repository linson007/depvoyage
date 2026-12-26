"""Convert an OTLP JSON export into a minimal DepVoyage observation manifest."""

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

from depvoyage.extractors import HTTP_METHODS, KAFKA_CLUSTER, KAFKA_TOPIC, endpoint, valid_table
from depvoyage.services import NAME


def strings(attributes):
    return {
        item["key"]: item["value"]["stringValue"]
        for item in attributes
        if isinstance(item["value"].get("stringValue"), str)
    }


def cluster_name(name):
    if not KAFKA_CLUSTER.fullmatch(name):
        raise ValueError("Expected a Kafka cluster name")
    return name


def database_name(name):
    if not NAME.fullmatch(name):
        raise ValueError("Expected a database name")
    return name


def telemetry_options(parser):
    parser.add_argument(
        "--sql-database",
        type=database_name,
        metavar="NAME",
        help="Include SQL client spans with this db.namespace and an explicit collection and operation",
    )
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--kafka",
        dest="kafka_cluster",
        action="store_const",
        const="",
        help="Include Kafka observations for unqualified topics",
    )
    group.add_argument(
        "--kafka-cluster",
        metavar="NAME",
        type=cluster_name,
        help="Include Kafka observations from one known cluster, qualifying each topic",
    )


def attribute(attributes, current, legacy):
    if current in attributes and legacy in attributes and attributes[current] != attributes[legacy]:
        return ""
    return attributes.get(current, attributes.get(legacy))


def kafka_event(kind, attributes, cluster):
    """Ignore ambiguous aliases, non-traffic operations and conflicting directions."""
    if attribute(attributes, "messaging.system.name", "messaging.system") != "kafka":
        return None
    topic = attribute(attributes, "messaging.destination.name", "messaging.destination")
    if not topic or not KAFKA_TOPIC.fullmatch(topic):
        return None
    op = attribute(attributes, "messaging.operation.type", "messaging.operation")
    client = kind in (3, "SPAN_KIND_CLIENT")
    if (kind in (4, "SPAN_KIND_PRODUCER") or (client and op)) and op in (None, "send", "publish"):
        relation = "observed_publish"
    elif (kind in (5, "SPAN_KIND_CONSUMER") or (client and op)) and op in (None, "process", "receive"):
        relation = "observed_consume"
    else:
        return None
    return relation, "topic:" + (cluster + "/" if cluster else "") + topic


def sql_event(attributes, database):
    """Only a named SQL collection and a single explicit operation can identify a table access."""
    if attribute(attributes, "db.system.name", "db.system") not in ("postgresql", "mysql", "mariadb"):
        return None
    if attributes.get("db.namespace") != database or attributes.get("db.name", database) != database:
        return None
    table = attributes.get("db.collection.name")
    if not table or attributes.get("db.sql.table", table) != table:
        return None
    target = f"table:{database}/{table}"
    if not valid_table(target):
        return None
    op = (attribute(attributes, "db.operation.name", "db.operation") or "").upper()
    if op == "SELECT":
        return "observed_read", target
    if op in ("INSERT", "UPDATE", "DELETE", "MERGE"):
        return "observed_write", target
    return None


def observations(
    export, environment, *, strict=False, kafka_cluster=None, sql_database=None, accept_time=None
):
    """Keep the latest observation for each directed interface, without message contents."""
    if kafka_cluster:
        cluster_name(kafka_cluster)
    if sql_database is not None:
        database_name(sql_database)
    latest = {}
    for resource in export["resourceSpans"]:
        attrs = strings(resource["resource"].get("attributes", []))
        service = attrs.get("service.name")
        env = attribute(attrs, "deployment.environment.name", "deployment.environment")
        if not service or ((strict or env is not None) and env != environment):
            continue
        for scope in resource.get("scopeSpans", []):
            for span in scope.get("spans", []):
                kind = span.get("kind")
                if kind not in (3, "SPAN_KIND_CLIENT") and kafka_cluster is None:
                    continue
                attributes = strings(span.get("attributes", []))
                messaging = "messaging.system.name" in attributes or "messaging.system" in attributes
                sql = "db.system.name" in attributes or "db.system" in attributes
                if (kafka_cluster is not None and messaging) or (sql_database is not None and sql):
                    if messaging and sql:
                        continue
                    if messaging:
                        event = kafka_event(kind, attributes, kafka_cluster)
                    elif kind in (3, "SPAN_KIND_CLIENT"):
                        event = sql_event(attributes, sql_database)
                    else:
                        continue
                    if not event:
                        continue
                    relation, target = event
                    method = ""
                elif kind in (3, "SPAN_KIND_CLIENT"):
                    target = endpoint(attributes.get("url.full", attributes.get("http.url", "")))
                    if not target:
                        continue
                    relation = "observed_call"
                    method = attributes.get("http.request.method", attributes.get("http.method", "")).upper()
                else:
                    continue
                stamp = int(span["startTimeUnixNano"])
                if accept_time and not accept_time(stamp):
                    continue
                key = ("service:" + service, target, relation, method if method in HTTP_METHODS else "")
                latest[key] = max(latest.get(key, 0), stamp)
    for (src, dst, relation, method), timestamp in sorted(latest.items()):
        if timestamp <= 0 or not re.fullmatch(r"service:[\w./-]+", src):
            raise ValueError("Invalid timestamp or service identifier")
        observed = datetime.fromtimestamp(timestamp // 10**9, timezone.utc)
        row = {
            "source": src,
            "relation": relation,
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
    telemetry_options(parser)
    args = parser.parse_args()
    from depvoyage.json_util import read_artifact

    try:
        rows = list(
            observations(
                json.loads(read_artifact(args.export)),
                args.environment,
                kafka_cluster=args.kafka_cluster,
                sql_database=args.sql_database,
            )
        )
    except (OSError, ValueError, KeyError, TypeError, AttributeError, OverflowError, RecursionError) as exc:
        parser.error(
            f"Invalid telemetry export ({type(exc).__name__}). Check required fields and batch size."
        )
    if not rows:
        sys.exit("No matching observations")
    for item in rows:
        print(json.dumps(item))
