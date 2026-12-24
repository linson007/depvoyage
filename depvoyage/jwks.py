"""Refresh trusted signing keys from one operator-selected HTTPS endpoint."""

import argparse
import http.client
import json
import os
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage.gateway import check_file
from depvoyage.json_util import unique


def fetch(url):
    parts = urlsplit(url)
    if parts.scheme != "https" or not parts.hostname or parts.username or parts.fragment:
        raise ValueError("Expected an HTTPS key URL")
    target = parts.path + ("?" + parts.query if parts.query else "")
    with closing(http.client.HTTPSConnection(parts.hostname, parts.port, timeout=15)) as connection:
        connection.request("GET", target or "/", headers={"Accept": "application/json"})
        response = connection.getresponse()
        body = response.read(1024 * 1024 + 1)
    if response.status != 200 or len(body) > 1024 * 1024:
        raise ValueError("Key endpoint returned an unusable response")
    return body


def select(body):
    """Keep only RSA verification keys. A partial or empty set never replaces a good one."""
    import jwt

    document = json.loads(body, object_pairs_hook=unique)
    keys = []
    for item in document["keys"]:
        if item.get("kty") != "RSA" or item.get("use", "sig") != "sig" or item.get("alg", "RS256") != "RS256":
            continue
        if "d" in item or not isinstance(item.get("kid"), str) or not item["kid"]:
            raise ValueError("Unexpected key material")
        key = {name: item[name] for name in ("kid", "kty", "n", "e")}
        key.update(use="sig", alg="RS256")
        if jwt.PyJWK.from_dict(key, algorithm="RS256").key.key_size < 2048:
            raise ValueError("Signing key below minimum size")
        keys.append(key)
    if not keys or len({key["kid"] for key in keys}) != len(keys):
        raise ValueError("Expected uniquely identified RSA signing keys")
    return keys


def refresh(policy, body):
    """Replace only the key set. Preserve grants and revocations."""
    keys = select(body)
    with policy.open() as handle:
        info = os.fstat(handle.fileno())
        check_file(info)
        document = json.load(handle, object_pairs_hook=unique)
    if document["jwks"]["keys"] == keys:
        return False
    document["jwks"] = {"keys": keys}

    def unchanged():
        # Do not overwrite an administrator's concurrent grant change.
        now = policy.stat()
        if (now.st_mtime_ns, now.st_ino) != (info.st_mtime_ns, info.st_ino):
            raise ValueError("Policy changed during refresh")

    write(policy, document, info.st_mode & 0o777, unchanged)
    return True


def write(policy, document, mode, check=lambda: None):
    fd, name = tempfile.mkstemp(dir=policy.parent)
    try:
        with os.fdopen(fd, "w") as handle:
            json.dump(document, handle, indent=2)
            handle.flush()
            os.fsync(handle.fileno())
        os.chmod(name, mode)
        check()
        os.replace(name, policy)
    finally:
        Path(name).unlink(missing_ok=True)


def compose(source, policy, body=None, keep=False):
    """Build a private policy from a mounted source file. Its grants always win.

    ``body`` supplies fetched keys. With ``keep`` a failed fetch reuses the last good
    keys, so a revocation applies even while the key endpoint is unavailable.
    """
    with source.open() as handle:
        if os.fstat(handle.fileno()).st_mode & 0o022:
            raise PermissionError("Others can change the policy source")
        document = json.load(handle, object_pairs_hook=unique)
    if not isinstance(document, dict) or not isinstance(document.get("subjects", {}), dict):
        raise ValueError("Expected an issuer policy")
    current = None
    if policy.exists():
        with policy.open() as handle:
            check_file(os.fstat(handle.fileno()), private=True)
            current = json.load(handle, object_pairs_hook=unique)
    if body is not None:
        document["jwks"] = {"keys": select(body)}
    elif keep and current:
        document["jwks"] = current["jwks"]
    if not document["jwks"]["keys"]:
        raise ValueError("No trusted signing keys")
    if document == current:
        return False
    write(policy, document, 0o600)
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy", type=Path, required=True)
    parser.add_argument("--url", help="jwks_uri from your identity provider")
    parser.add_argument("--source", type=Path, help="Administrator's policy to copy into a private file")
    parser.add_argument("--interval", type=int, default=0)
    args = parser.parse_args()
    if not args.url and not args.source:
        parser.error("Set --url, --source or both")
    while True:
        failed = None
        usable = False
        try:
            body = None
            try:
                body = fetch(args.url) if args.url else None
                if body is not None:
                    select(body)
            except Exception as exc:
                if not args.source:
                    raise
                failed, body = type(exc).__name__, None
            if args.source:
                changed = compose(args.source, args.policy, body, keep=bool(args.url))
            else:
                changed = refresh(args.policy, body)
            usable = True
            if changed or not args.interval:
                print(json.dumps({"changed": changed}), flush=True)
        except Exception as exc:
            failed = type(exc).__name__
        if failed:
            print(json.dumps({"error": failed, "kept_previous_keys": True}), file=sys.stderr, flush=True)
        if not args.interval:
            return 0 if usable else 1
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
