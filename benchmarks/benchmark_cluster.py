"""Opt-in payment RPC fault exercise on a disposable local kind cluster."""

import argparse
import json
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from benchmarks.benchmark_payment import EXPECTED, diagnose, prepare

BASE = "node:26-alpine@sha256:5f34ae846dc28d3666d2929d94301a3cf79ca946c36f467525ee869dfb171e33"


def pod(name, image, mode):
    args = ["node", "--permission", "--allow-net", "--allow-fs-read=/app", "payment_trace.cjs", mode]
    container = {
        "name": name,
        "image": image,
        "imagePullPolicy": "Never",
        "env": [{"name": "KIND_PAYMENT", "value": "1"}],
        "command": args,
        "securityContext": {"allowPrivilegeEscalation": False, "capabilities": {"drop": ["ALL"]}},
    }
    if name == "checkout":
        args.append("50051")
    else:
        container["readinessProbe"] = {"tcpSocket": {"port": 50051}, "periodSeconds": 1}
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {"name": name, "labels": {"app": name}},
        "spec": {
            "restartPolicy": "Never",
            "automountServiceAccountToken": False,
            "activeDeadlineSeconds": 90,
            "containers": [container],
        },
    }


def exercise(repo, cluster, tmp):
    root = tmp / "app"
    root.mkdir()
    prepare(repo, root)
    (root / "Dockerfile").write_text(
        f"FROM {BASE}\nWORKDIR /app\nCOPY *.js *.cjs *.json *.proto ./\nCOPY node_modules ./node_modules\nUSER node\n"
    )
    config = tmp / "kubeconfig"
    config.write_bytes(subprocess.check_output(["kind", "get", "kubeconfig", "--name", cluster]))
    image = f"depvoyage-payment:{uuid4().hex}"

    def run(*cmd, data=None):
        return subprocess.check_output(cmd, input=data, timeout=180)

    run("docker", "build", "-q", "-t", image, str(root))
    try:
        run("kind", "load", "docker-image", "--name", cluster, image)
    finally:
        run("docker", "image", "rm", image)
    report = {}
    for mode in EXPECTED:
        namespace = "payment-" + mode + "-" + uuid4().hex[:6]

        def kube(*args, data=None, namespace=namespace):
            return run("kubectl", "--kubeconfig", str(config), "-n", namespace, *args, data=data)

        kube("create", "namespace", namespace)
        kube("create", "service", "clusterip", "payment", "--tcp=50051:50051")
        for name in ("payment", "checkout"):
            kube("create", "-f", "-", data=json.dumps(pod(name, image, mode)).encode())
            if name == "payment":
                kube("wait", "--for=condition=Ready", "pod/payment", "--timeout=60s")
                kube(
                    "wait",
                    "--for=jsonpath={.endpoints[0].conditions.ready}=true",
                    "endpointslice",
                    "-l",
                    "kubernetes.io/service-name=payment",
                    "--timeout=60s",
                )
        spans = []
        for name in ("checkout", "payment"):
            kube("wait", "--for=jsonpath={.status.phase}=Succeeded", "pod/" + name, "--timeout=60s")
            spans.extend(json.loads(kube("logs", name).splitlines()[-1])["resourceSpans"])
        report[mode] = diagnose({"resourceSpans": spans})
    return report


def run_cluster(repo):
    cluster = "depvoyage-" + uuid4().hex[:12]
    with TemporaryDirectory() as tmp:
        root = Path(tmp).resolve()
        options = ["--name", cluster, "--kubeconfig", str(root / "config")]
        try:
            subprocess.run(["kind", "create", "cluster", *options, "--wait", "120s"], check=True)
            return exercise(repo, cluster, root)
        finally:
            subprocess.run(["kind", "delete", "cluster", *options], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    result = run_cluster(parser.parse_args().repo)
    print(json.dumps(result))
    if result != EXPECTED:
        raise SystemExit(1)
