"""Measure direct call evidence on pinned public snapshots without running applications."""

import argparse
import json
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from depvoyage import engine, git_sources, graph, java_analysis, py_links

REVISIONS = {
    "boutique": {"GoogleCloudPlatform/microservices-demo": "097f332bca595d1fa12c1550cf993467bbf5dab3"},
    "kafka": {"apache/kafka": "a29de54868e22ec544e7e6dfbc01f13e51641e8e"},
    "medusa": {"medusajs/medusa": "fe3f6c02851df71a5ce14d83ba7d5dea755582d0"},
    "otel": {"open-telemetry/opentelemetry-demo": "312df1f4dd3e8e32800bf1be195d85057e0daf20"},
    "saleor": {"saleor/saleor": "30e96205b5ec2045a8f298aea62f831a296eecfe"},
    "socks": {
        "microservices-demo/payment": "384e33447dda5334187517dda09566c9a17fd6af",
        "microservices-demo/shipping": "9c0fbfa31895dd029d44d3434de93f64cd71f87b",
        "microservices-demo/orders": "546a10c92d1ff9998c21f3849f5b95a0f14430a0",
    },
    "spring": {"spring-petclinic/spring-petclinic-microservices": "d7f2bb11fb82f8d9de7ce894f920fa8ca5dfda63"},
}
COMPILER = dict(boutique="go", otel="go", spring="java", socks="java", medusa="typescript", kafka="java")

# Each row gives a source call site, the intended implementation and a symbol.
# Service probes deliberately skip local client wrappers and generated stubs.
B = "microservices-demo/src/"
OTEL = "opentelemetry-demo/src/"
S = "src/main/java/works/weave/socks/"
ORDERS = "orders/" + S + "orders/controllers/OrdersController.java"
P = "/src/main/java/org/springframework/samples/petclinic/"
GATEWAY = "spring-petclinic-microservices/spring-petclinic-api-gateway" + P + "api/application/"
CANCEL = "saleor/saleor/graphql/order/mutations/order_cancel.py"
M = "medusa/packages/core/core-flows/src/order/"
K = "kafka/clients/src/main/java/org/apache/kafka/clients/producer/"
PROBES = {
    "boutique": [
        (
            "service",
            B + "checkoutservice/main.go",
            351,
            B + "productcatalogservice/product_catalog.go",
            47,
            "GetProduct",
        ),
        (
            "service",
            B + "checkoutservice/main.go",
            377,
            B + "paymentservice/server.js",
            41,
            "ChargeServiceHandler",
        ),
        ("service", B + "checkoutservice/main.go", 394, B + "shippingservice/main.go", 142, "ShipOrder"),
        ("local", B + "checkoutservice/main.go", 252, B + "checkoutservice/main.go", 376, "chargeCard"),
    ],
    "otel": [
        ("service", OTEL + "checkout/main.go", 476, OTEL + "product-catalog/main.go", 388, "GetProduct"),
        ("service", OTEL + "checkout/main.go", 512, OTEL + "payment/index.js", 12, "chargeServiceHandler"),
        ("local", OTEL + "checkout/main.go", 260, OTEL + "checkout/main.go", 503, "chargeCard"),
    ],
    "socks": [
        ("service", ORDERS, 85, "payment/service.go", 41, "Authorise"),
        (
            "service",
            ORDERS,
            101,
            "shipping/" + S + "shipping/controllers/ShippingController.java",
            40,
            "postShipping",
        ),
        (
            "local",
            ORDERS,
            86,
            "orders/" + S + "orders/config/OrdersConfigurationProperties.java",
            11,
            "getPaymentUri",
        ),
    ],
    "spring": [
        (
            "service",
            GATEWAY + "CustomersServiceClient.java",
            37,
            "spring-petclinic-microservices/spring-petclinic-customers-service"
            + P
            + "customers/web/OwnerResource.java",
            68,
            "findOwner",
        ),
        (
            "service",
            GATEWAY + "VisitsServiceClient.java",
            45,
            "spring-petclinic-microservices/spring-petclinic-visits-service"
            + P
            + "visits/web/VisitResource.java",
            73,
            "read",
        ),
        (
            "local",
            GATEWAY + "VisitsServiceClient.java",
            45,
            GATEWAY + "VisitsServiceClient.java",
            50,
            "joinIds",
        ),
    ],
    "saleor": [
        ("local", CANCEL, 59, "saleor/saleor/order/actions.py", 422, "cancel_order"),
        ("local", CANCEL, 66, "saleor/saleor/giftcard/utils.py", 381, "deactivate_order_gift_cards"),
        (
            "local",
            "saleor/saleor/order/actions.py",
            436,
            "saleor/saleor/order/events.py",
            341,
            "order_canceled_event",
        ),
    ],
    "medusa": [
        ("local", M + "workflows/cancel-order.ts", 272, M + "steps/cancel-orders.ts", 23, "cancelOrdersStep"),
    ],
    "kafka": [
        ("local", K + "KafkaProducer.java", 745, K + "internals/Sender.java", 987, "wakeup"),
    ],
}


def prepare(root, project, fetch):
    for slug, sha in REVISIONS[project].items():
        repo = root / slug.split("/")[1]
        if fetch:
            repo.mkdir(parents=True)
            git_sources.git(repo, "init", "-q")
            git_sources.git(
                repo, "fetch", "-q", "--depth=1", "--no-tags", f"https://github.com/{slug}.git", sha
            )
            git_sources.git(repo, "update-ref", "HEAD", sha)
    check_heads(root, project)
    for _, src, line, dst, end, symbol in PROBES[project]:
        for file, n, token in ((src, line, ""), (dst, end, symbol)):
            name, path = file.split("/", 1)
            lines = git_sources.git(root / name, "show", f"HEAD:{path}").decode().splitlines()
            if not 1 <= n <= len(lines) or not lines[n - 1].strip() or token not in lines[n - 1]:
                raise ValueError(f"Review label at {file}:{n}")


def check_heads(root, project):
    expected = {slug.split("/")[1] + "/": sha for slug, sha in REVISIONS[project].items()}
    if git_sources.heads(git_sources.repositories(root, engine.SKIP)) != expected:
        raise ValueError(f"Expected only pinned {project} repositories in {root}")
    return expected


def score(db, probe):
    kind, src, line, dst, end, symbol = probe
    targets = {
        row[0]
        for row in db.execute(
            "SELECT dst FROM edges WHERE path=? AND line=? AND rel IN ('java_calls','go_calls','ts_calls','ts_workflow')",
            (src, line),
        )
    }
    for (node,) in db.execute(
        "SELECT node FROM bindings WHERE path=? AND line=? AND role='py_calls'", (src, line)
    ):
        targets.update(
            row[2] for row in py_links.neighbors(db, node) if row[1] == "py_calls" and row[3:5] == (src, line)
        )
    matched = any(
        t.split(":", 1)[-1].startswith(dst + ".") and t.split("(")[0].endswith("." + symbol) for t in targets
    )
    # Accept the same explicit contract path as the Angular/Spring evaluation.
    routes = db.execute(
        """SELECT h.dst FROM edges c JOIN edges o ON c.dst=o.src JOIN edges h ON o.dst=h.src
        WHERE c.path=? AND c.line=? AND c.rel='ts_http' AND o.rel='defines_operation'
        AND h.path=? AND h.rel='implemented_by'""",
        (src, line, dst),
    )
    implementations = sorted({handler for (handler,) in routes})
    matched |= any(handler.endswith("." + symbol) for handler in implementations)
    # Require a path visible through the same traversal exposed to MCP clients.
    rpc_targets, spring_targets = [], []
    for caller, rel, handler in db.execute(
        """SELECT DISTINCT c.src,c.rel,h.dst FROM edges c JOIN edges h ON c.dst=h.src
           WHERE c.path=? AND c.line=? AND h.path=?
           AND ((c.rel='grpc_calls' AND h.rel IN ('grpc_go_handler','grpc_handler'))
             OR (c.rel IN ('webclient_calls','java_http') AND h.rel IN ('spring_handler','go_http_handler'))) ORDER BY 1,2,3""",
        (src, line, dst),
    ):
        path = graph.run(db, "find_path", node=caller, end=handler, direction="forward", depth=2)["evidence"]
        if len(path) == 2 and path[0]["relation"] == rel and path[0]["line"] == line:
            (rpc_targets if rel == "grpc_calls" else spring_targets).append(handler)
    matched |= any(handler.endswith("." + symbol) for handler in rpc_targets + spring_targets)
    return dict(
        spring_targets=spring_targets,
        rpc_targets=rpc_targets,
        kind=kind,
        source=f"{src}:{line}",
        target=f"{dst}:{end}",
        symbol=symbol,
        recovered=matched,
        direct_targets=sorted(targets),
        contract_targets=implementations,
    )


def deployment_probes(db):
    """Separate deployment-level probes from the original call-site labels."""
    prefix = "k8s:microservices-demo/default/Deployment/"
    checks = []
    for service in ("productcatalogservice", "shippingservice", "paymentservice"):
        result = graph.run(
            db,
            "find_path",
            node=prefix + "checkoutservice",
            end=prefix + service,
            direction="forward",
            depth=3,
        )
        facts = result["evidence"]
        checks.append(
            dict(
                service=service,
                recovered=[f["relation"] for f in facts]
                == ["configured_address", "service_dns", "selects_workload"],
                citations=[f["evidence"] for f in facts],
            )
        )
    return checks


def measure(root, project, compiled, java_modules=False):
    compiler = COMPILER.get(project) if compiled else None
    if java_modules:
        compiler = "java_modules"
    flags = {compiler: True} if compiler else {}
    expected = check_heads(root, project)
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(Path(tmp) / "index.sqlite")) as db:
        timings = {}
        for key in ("cold_ms", "refresh_ms"):
            start = perf_counter()
            result = engine.index(db, root, True, **flags)
            timings[key] = round((perf_counter() - start) * 1000, 2)
            if dict(db.execute("SELECT prefix,head FROM revisions")) != expected:
                raise ValueError("Snapshot changed during benchmark")
        if result["reindexed"] or result["removed"]:
            raise ValueError("Unchanged refresh did work")
        return dict(
            project=project,
            deployments=deployment_probes(db) if project == "boutique" else [],
            revisions=REVISIONS[project],
            compiler=compiler,
            **timings,
            files=db.execute("SELECT count(*) FROM files").fetchone()[0],
            errors=result["errors"],
            probes=[score(db, p) for p in PROBES[project]],
        )


def kafka_clients(root):
    """Isolate the Java client module when whole-repository javac exceeds its time budget."""
    head = check_heads(root, "kafka")["kafka/"]
    repo = root / "kafka"
    entries = (
        (path, oid)
        for path, oid in git_sources.changes(repo, None, head, engine.SKIP)
        if oid and path.startswith("clients/src/main/java/") and path.endswith(".java")
    )
    files = {"kafka/" + path: data for path, data in git_sources.blobs(repo, entries)}
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        engine.index(db, Path(tmp))
        start = perf_counter()
        engine.store_compiled(db, files, java_analysis.compile_files)
        return dict(
            project="kafka",
            revisions=REVISIONS["kafka"],
            compiler="java",
            scope="clients/src/main/java",
            files=len(files),
            compile_and_store_ms=round((perf_counter() - start) * 1000, 2),
            errors=db.execute(
                "SELECT path,error FROM files WHERE error IS NOT NULL ORDER BY path"
            ).fetchall(),
            probes=[score(db, p) for p in PROBES["kafka"]],
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--fetch", action="store_true")
    source.add_argument("--root", type=Path)
    parser.add_argument("--project", choices=sorted(REVISIONS), action="append")
    parser.add_argument("--compiled", action="store_true", help="Enable the selected compiler per project")
    parser.add_argument("--strict", action="store_true", help="Fail on file errors or missed positive probes")
    parser.add_argument("--kafka-clients", action="store_true", help="Run only the Kafka Java client module")
    parser.add_argument(
        "--java-modules", action="store_true", help="Run Kafka with separate javac source sets"
    )
    args = parser.parse_args()
    if args.java_modules:
        if args.project or args.kafka_clients or args.compiled:
            parser.error("--java-modules selects the Kafka project and compiler")
        args.project = ["kafka"]
    if args.kafka_clients:
        if args.project or args.compiled:
            parser.error("--kafka-clients selects its own project and compiler")
        args.project = ["kafka"]
    failed = incomplete = False
    for project in dict.fromkeys(args.project or REVISIONS):
        with TemporaryDirectory() as tmp:
            root = Path(tmp) if args.fetch else args.root / project
            prepare(root, project, args.fetch)
            try:
                report = (
                    kafka_clients(root)
                    if args.kafka_clients
                    else measure(root, project, args.compiled, args.java_modules)
                )
            except (subprocess.TimeoutExpired, subprocess.CalledProcessError) as exc:
                print(
                    json.dumps(dict(project=project, revisions=REVISIONS[project], error=type(exc).__name__)),
                    flush=True,
                )
                incomplete = True
                continue
            print(json.dumps(report), flush=True)
            failed |= bool(report["errors"]) or any(
                not p["recovered"] for p in report["probes"] + report.get("deployments", [])
            )
    if incomplete or (failed and args.strict):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
