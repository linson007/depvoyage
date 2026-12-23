"""CI integrations run only when requested by an operator, outside MCP."""

import hashlib
import http.client
import json
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import quote

from depvoyage import connections, git_sources

OPENAPI = {"openapi.json", "openapi.yaml", "openapi.yml"}


def tool_for(path):
    if path.endswith((".avsc", ".proto")):
        return "schema_registry"
    if Path(path).name in OPENAPI:
        return "oasdiff"


def blob(db, root, path, digest):
    """Read bytes from the pinned Git tree. Never fall back to a dirty file."""
    prefix = path.partition("/")[0] + "/"
    row = db.execute("SELECT prefix,head FROM revisions WHERE prefix IN ('',?)", (prefix,)).fetchone()
    if not row or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", row[1]):
        raise ValueError("Live checks require Git snapshots")
    prefix, sha = row
    if path[len(prefix) :].startswith("@springdoc/"):
        spec = db.execute("SELECT body FROM spring_specs WHERE path=?", (path,)).fetchone()
        if not spec or hashlib.sha256(spec[0]).hexdigest() != digest:
            raise ValueError("Generated contract digest mismatch")
        return spec[0]
    checkout = (root / prefix).resolve(strict=True)
    if not checkout.is_relative_to(root.resolve()):
        raise ValueError("Checkout outside source root")
    data = git_sources.git(checkout, "cat-file", "blob", sha + ":" + path[len(prefix) :])
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError("Contract digest mismatch")
    return data


def openapi_check(binary, before, after):
    """Treat tool errors separately from an incompatible change."""
    with TemporaryDirectory() as tmp:
        for name, value in (("old.yaml", before), ("new.yaml", after)):
            (Path(tmp) / name).write_bytes(value)
        run = subprocess.run(
            [
                str(binary.resolve(strict=True)),
                "breaking",
                "old.yaml",
                "new.yaml",
                "--format",
                "json",
                "--allow-external-refs=false",
                "--fail-on",
                "ERR",
            ],
            cwd=tmp,
            env={"HOME": tmp, "PATH": os.defpath},
            capture_output=True,
            stdin=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    if run.returncode not in (0, 1):
        raise ValueError("oasdiff unavailable")
    try:
        changes = json.loads(run.stdout)
    except ValueError as exc:
        raise ValueError("oasdiff did not produce a report") from exc
    if not isinstance(changes, list) or any(
        not isinstance(r, dict) or not isinstance(r.get("id"), str) or type(r.get("level")) is not int
        for r in changes
    ):
        raise ValueError("Unsupported oasdiff output")
    breaking = [r["id"] for r in changes if r["level"] >= 3]
    if bool(breaking) != bool(run.returncode):
        raise ValueError("Inconsistent oasdiff result")
    return {"compatible": not breaking, "errors": len(breaking), "rules": sorted(set(breaking))[:25]}


def registry_check(endpoint, subject, path, data):
    if not isinstance(subject, str) or subject in ("", ".", "..") or len(subject) > 512:
        raise ValueError("Expected an explicit Schema Registry subject")
    payload = {"schemaType": "AVRO" if path.endswith(".avsc") else "PROTOBUF", "schema": data.decode()}
    result = connections.post(
        endpoint,
        "/compatibility/subjects/" + quote(subject, safe="") + "/versions",
        payload,
        authorization=os.environ.get("DEPVOYAGE_REGISTRY_AUTHORIZATION"),
    )
    if type(result.get("is_compatible")) is not bool:
        raise ValueError("Expected Schema Registry compatibility verdict")
    return {"compatible": result["is_compatible"], "subject": subject}


def run(base, head, old, new, changed, root, *, oasdiff=None, registry=None, subjects=None, failures=None):
    for path in changed:
        tool = tool_for(path)
        if tool == "oasdiff" and oasdiff and path in old and path in new:
            try:
                verdict = openapi_check(
                    oasdiff, blob(base, root, path, old[path]), blob(head, root, path, new[path])
                )
            except (ValueError, OSError, subprocess.SubprocessError) as exc:
                if failures is None:
                    raise
                failures.append({"path": path, "error": type(exc).__name__})
                continue
        elif tool == "schema_registry" and registry and path in subjects and path in new:
            try:
                verdict = registry_check(registry, subjects[path], path, blob(head, root, path, new[path]))
            except (ValueError, OSError, http.client.HTTPException, subprocess.SubprocessError) as exc:
                if failures is None:
                    raise
                failures.append({"path": path, "error": type(exc).__name__})
                continue
        else:
            continue
        yield {
            "tool": tool,
            "path": path,
            "base_digest": old.get(path),
            "head_digest": new.get(path),
            **verdict,
        }
