"""Publish only aggregate probe results from the fictional cancellation lab."""

import argparse
import json
from pathlib import Path


def export_checks(workspace):
    """Check native export records directly, before DepVoyage path or symbol matching."""
    graph = json.loads((workspace / "graphify-out/graph.json").read_text())
    calls = {(e["source"], e["target"]) for e in graph["links"] if e["relation"] == "calls"}
    contracts = json.loads((workspace / ".repowise-workspace/contracts.json").read_text())
    records = {
        (c["repo"], c["role"], c["contract_id"], c["symbol_id"])
        for c in contracts["contracts"]
    }
    return {
        "graphify": [
            ("shipping_listener_listen", "shipping_status_lookup") in calls,
            ("warehouse_release_release", "warehouse_release_release_stock") in calls,
        ],
        "repowise": [
            ("orders", "provider", "http::POST::/v1/orders/cancel",
             "OrderController.java::OrderController::cancel") in records,
            ("shipping", "consumer", "topic::order.cancelled", "listener.ts::listen") in records,
            ("warehouse", "consumer", "topic::order.cancelled", "release.py::release") in records,
            ("warehouse", "consumer", "http::POST::/release", "release.py::release_stock") in records,
        ],
    }


def comparison(lab):
    stats = json.loads((lab / "results.json").read_text())
    if stats["fixture"] != "curated" or stats["typescript"]:
        raise ValueError("Use the curated lab without the TypeScript compiler")
    modes = {}
    for mode, row in stats["modes"].items():
        if row["truncated"]:
            raise ValueError(f"Incomplete traversal for {mode}")
        modes[mode] = {
            "hits": row["hits"],
            "endpoints": len(row["reachable_endpoints"]),
            "false_links": len(row["false_links"]),
        }
    return {"exports": export_checks(lab / "repos"), "modes": modes}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("lab", type=Path)
    print(json.dumps(comparison(parser.parse_args().lab), indent=2))
