"""Opt-in runtime check of the pinned Astronomy Shop payment function (Node 26 + npm)."""

import argparse
import hashlib
import json
import os
import select
import shutil
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.benchmark_public import REVISIONS
from depvoyage import engine, git_sources, incidents

DIGESTS = {
    "demo.proto": "28e2c4badedcbed88543afdafc8c60f9d9e9e5cc499ee3b7098a6438d3deaf85",
    "charge.js": "2e916d312f029f3fe912d4bbc8d533eaaaa94d84e5884e5b7e6ae4a9e2f4fbad",
    "package-lock.json": "0316e2bc1588dc56ada72e9a8420d70c9644b6a94cc809427a4b3836f46a9429",
    "package.json": "97fb6341d30919f7ac105b57afac93a3964bd9d9294928c652622dbe07aadf9b",
}


EXPECTED = {
    "fail": {"status": "inconclusive", "candidates": ["payment"]},
    "healthy": {"status": "no_observed_failure", "candidates": []},
}


def diagnose(payload):
    rows = list(incidents.convert(payload, "test"))
    if len(rows) != 2 or len({r["trace"] for r in rows}) != 1:
        raise ValueError("Expected two spans in one trace")
    services = {r["service"]: r for r in rows}
    if services["payment"].get("parent") != services["checkout"]["span"]:
        raise ValueError("Missing remote parent")
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(tmp)
        (root / "capture.incident.jsonl").write_text("".join(json.dumps(row) + "\n" for row in rows))
        if engine.index(db, root)["errors"]:
            raise ValueError("Invalid OTLP evidence")
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {
                "name": "diagnose_incident",
                "arguments": {"trace": rows[0]["trace"], "environment": "test"},
            },
        }
        reply = json.loads(engine.dispatch(db, request)["result"]["content"][0]["text"])
        return {
            "status": reply["analysis"]["status"],
            "candidates": [reply["evidence"][i]["service"] for i in reply["candidates"]],
        }


def prepare(repo, root):
    sha = REVISIONS["otel"]["open-telemetry/opentelemetry-demo"]
    for filename, digest in DIGESTS.items():
        folder = "pb" if filename == "demo.proto" else "src/payment"
        body = git_sources.git(repo, "show", f"{sha}:{folder}/{filename}")
        if hashlib.sha256(body).hexdigest() != digest:
            raise ValueError(f"Unexpected source for {filename}")
        (root / filename).write_bytes(body)
    (root / "logger.js").touch()
    shutil.copy(Path(__file__).with_name("payment_trace.cjs"), root)
    env = {"PATH": os.environ["PATH"], "HOME": str(root)}
    subprocess.run(
        ["npm", "ci", "--ignore-scripts", "--no-audit", "--no-fund"],
        cwd=root,
        env=env,
        stdout=subprocess.DEVNULL,
        check=True,
        timeout=180,
    )
    return env


def run(repo):
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        env = prepare(repo, root)
        report = {}
        for mode in ("fail", "healthy"):
            cmd = [
                "node",
                "--permission",
                "--allow-net",
                f"--allow-fs-read={root}",
                "payment_trace.cjs",
                mode,
            ]
            with subprocess.Popen(cmd, cwd=root, env=env, stdout=subprocess.PIPE) as server:
                try:
                    if not select.select([server.stdout], [], [], 15)[0]:
                        raise TimeoutError("Payment server did not start")
                    port = int(server.stdout.readline())
                    client = subprocess.check_output([*cmd, str(port)], cwd=root, env=env, timeout=15)
                    payment, _ = server.communicate(timeout=15)
                    if server.returncode:
                        raise RuntimeError("Payment trace failed")
                finally:
                    if server.poll() is None:
                        server.kill()
            report[mode] = diagnose(
                {"resourceSpans": json.loads(client)["resourceSpans"] + json.loads(payment)["resourceSpans"]}
            )
        return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "repo", type=Path, help="Git repository containing the pinned opentelemetry-demo revision"
    )
    report = run(parser.parse_args().repo)
    print(json.dumps(report))
    if report != EXPECTED:
        raise SystemExit(1)
