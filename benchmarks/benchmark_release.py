"""Portable regression bounds. Use separate processes to isolate peak process memory."""

import json
import subprocess
import sys


def run(name, *args):
    return json.loads(
        subprocess.check_output([sys.executable, "-m", "benchmarks.benchmark_" + name, *args], timeout=120)
    )


def measure():
    compact = run("review", "--rounds", "3")[1]
    inventory = run("review", "--files", "100000", "--rounds", "12")
    pages = run("pages", "--services", "5000", "--rounds", "3")
    return {
        "files_ms": inventory["reads"]["files"]["first_ms"],
        "after_write_ms": inventory["after_concurrent_commit_ms"],
        "memory_mib": inventory["peak_process_mib"],
        "impact_p95_ms": inventory["reads"]["impact"]["p95_ms"],
        "pages_ms": pages["median_ms"]["single_traversal"],
        "compact_bytes": compact["list_response_bytes"],
    }


if __name__ == "__main__":
    metrics = measure()
    targets = dict(
        files_ms=500, after_write_ms=300, memory_mib=250, impact_p95_ms=20, pages_ms=150, compact_bytes=6000
    )
    # CPU timings vary on shared runners. Keep targets visible alongside coarse fail limits.
    limits = dict(
        files_ms=1000, after_write_ms=900, memory_mib=250, impact_p95_ms=200, pages_ms=750, compact_bytes=6000
    )
    print(json.dumps(dict(measured=metrics, targets=targets, ci_limits=limits), indent=2))
    if any(metrics[k] > v for k, v in limits.items()):
        raise SystemExit("Review benchmark exceeded a CI regression limit.")
