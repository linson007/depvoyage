"""Resolve a complete deployment view without updating a checkout or a cluster."""

import json
import re
import subprocess

from depvoyage.json_util import unique, read_artifact


def deployment_pins(document, namespace, checkouts=()):
    """Use rollout-complete Deployment pod templates carrying explicit provenance."""
    if not isinstance(document, dict) or document.get("kind") not in ("DeploymentList", "List"):
        raise ValueError("Expected kubectl get deployments -o json")
    if not isinstance(document.get("items"), list) or document.get("metadata", {}).get("continue"):
        raise ValueError("Expected a complete deployment list")
    commits = {}
    for item in document["items"]:
        if item.get("kind", "Deployment") != "Deployment":
            continue
        metadata = item["metadata"]
        if metadata["namespace"] != namespace:
            continue
        spec = item["spec"]
        template = spec["template"]["metadata"]
        annotations = template.get("annotations") or {}
        if "depvoyage.io/checkout" not in annotations:
            continue
        name = annotations["depvoyage.io/checkout"]
        if not isinstance(name, str) or not re.fullmatch(r"[\w.-]+", name) or name == "..":
            raise ValueError("Expected a checkout name or . for one repository")
        if checkouts and name not in checkouts:
            continue
        status = item["status"]
        desired = spec.get("replicas", 1)
        generation = metadata["generation"]
        if (
            metadata.get("deletionTimestamp")
            or type(desired) is not int
            or desired < 1
            or type(generation) is not int
            or generation < 1
            or status.get("observedGeneration") != generation
            or any(
                status.get(key) != desired
                for key in ("replicas", "readyReplicas", "availableReplicas", "updatedReplicas")
            )
            or status.get("unavailableReplicas", 0)
            or status.get("terminatingReplicas", 0)
        ):
            raise ValueError("Deployment not fully rolled out")
        revision = annotations.get(
            "depvoyage.io/revision", (template.get("labels") or {}).get("app.kubernetes.io/version")
        )
        if not isinstance(revision, str) or not re.fullmatch(r"[a-f0-9]{40}(?:[a-f0-9]{24})?", revision):
            raise ValueError("Deployment needs a full Git commit ID")
        if commits.setdefault(name, revision) != revision:
            raise ValueError("Multiple active revisions for one checkout")
    if checkouts and set(checkouts) != commits.keys():
        raise ValueError("Missing selected deployment")
    if not commits or ("." in commits and len(commits) > 1):
        raise ValueError("No unambiguous deployment view")
    return [sha if repo == "." else repo + "=" + sha for repo, sha in sorted(commits.items())]


def discover(namespace, export=None, context=None, checkouts=()):
    if not namespace or bool(export) == bool(context):
        raise ValueError("Specify a namespace and exactly one deployment source")
    if export:
        data = read_artifact(export)
    else:
        data = subprocess.check_output(
            [
                "kubectl",
                "--context=" + context,
                "--namespace=" + namespace,
                "--request-timeout=20s",
                "get",
                "deployments",
                "-o",
                "json",
            ],
            timeout=30,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    return deployment_pins(json.loads(data, object_pairs_hook=unique), namespace, checkouts)
