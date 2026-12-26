"""Bind trusted CI compiler exports to Git revisions without executing project builds."""

import argparse
import hashlib
import json
import re
from collections import defaultdict
from pathlib import Path

from depvoyage import java_context, scip
from depvoyage.json_util import read_artifact, unique


def artifact(root, name):
    """Only regular files below the operator-supplied bundle directory."""
    if not isinstance(name, str) or "\\" in name or any(p in ("", ".", "..") for p in name.split("/")):
        raise ValueError("Expected a bundle-relative SCIP artifact")
    path = root / name
    if path.suffix not in (".scip", ".json") or not path.is_file() or root not in path.resolve().parents:
        raise ValueError("Expected a .scip or .json artifact inside the bundle")
    return path


def validate(record):
    if (
        not isinstance(record, dict)
        or set(record) != {"prefix", "commit", "artifact", "sha256"}
        or not all(isinstance(value, str) for value in record.values())
        or not re.fullmatch(r"(?:[^/\\]+/)?", record["prefix"])
        or record["prefix"] in ("./", "../")
        or not re.fullmatch(r"[0-9a-f]{40}(?:[0-9a-f]{24})?", record["commit"])
        or not re.fullmatch(r"[0-9a-f]{64}", record["sha256"])
    ):
        raise ValueError("Expected a checkout prefix, full Git commit, artifact and SHA-256")


def bundle(root, exports):
    records = []
    for name, commit, filename in exports:
        data = read_artifact(artifact(root.resolve(), filename))
        record = dict(
            prefix="" if name == "." else name.rstrip("/") + "/",
            commit=commit,
            artifact=filename,
            sha256=hashlib.sha256(data).hexdigest(),
        )
        validate(record)
        records.append(record)
    return records


def refresh(db, manifest):
    """An explicit manifest replaces all previously managed checkouts atomically."""
    if not db.in_transaction:
        raise ValueError("Expected an index transaction")
    if (
        manifest is None
        and not db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='scip_imports'"
        ).fetchone()
    ):
        return
    db.execute("""CREATE TABLE IF NOT EXISTS scip_imports(
        prefix TEXT PRIMARY KEY, head TEXT, digest TEXT)""")
    db.execute("""DELETE FROM scip_imports WHERE NOT EXISTS (
        SELECT 1 FROM occurrences o WHERE o.prefix=scip_imports.prefix AND o.head=scip_imports.head)""")
    if manifest is None:
        return
    if manifest.stat().st_size > 1024 * 1024:
        raise ValueError("SCIP manifest exceeds 1 MiB")
    records = json.loads(read_artifact(manifest), object_pairs_hook=unique)
    if not isinstance(records, list) or len(records) > 1000:
        raise ValueError("Expected a list of up to 1000 SCIP exports")
    revisions = dict(db.execute("SELECT prefix,head FROM revisions"))
    previous = dict(db.execute("SELECT prefix,digest FROM scip_imports"))
    grouped = defaultdict(list)
    files = set()
    root = manifest.resolve().parent
    for record in records:
        validate(record)
        prefix = record["prefix"]
        if revisions.get(prefix) != record["commit"]:
            raise ValueError("SCIP export must match the indexed revision")
        path = artifact(root, record["artifact"])
        if path.resolve() in files:
            raise ValueError("Duplicate SCIP artifact")
        files.add(path.resolve())
        grouped[prefix].append((path, record["sha256"]))
    summary = dict(imported=0, reused=0, removed=0, new_occurrences=0)
    for prefix in previous.keys() - grouped.keys():
        db.execute("DELETE FROM occurrences WHERE prefix=?", (prefix,))
        db.execute("DELETE FROM scip_imports WHERE prefix=?", (prefix,))
        summary["removed"] += 1
    for prefix, exports in grouped.items():
        head = revisions[prefix]
        fingerprint = sorted((path.suffix, digest) for path, digest in exports)
        key = hashlib.sha256(json.dumps([head, fingerprint]).encode()).hexdigest()
        reuse = previous.get(prefix) == key
        if not reuse:
            db.execute("DELETE FROM occurrences WHERE prefix=?", (prefix,))
        for path, digest in exports:
            data = read_artifact(path)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("SCIP artifact checksum differs from the manifest")
            if not reuse:
                summary["new_occurrences"] += java_context.install(db, scip.decode(path, data), prefix, head)
        db.execute("INSERT OR REPLACE INTO scip_imports VALUES(?,?,?)", (prefix, head, key))
        summary["reused" if reuse else "imported"] += 1
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--directory", type=Path, default=Path("."), help="Directory containing the manifest and artifacts"
    )
    parser.add_argument(
        "--checkout",
        action="append",
        nargs=3,
        required=True,
        metavar=("NAME", "COMMIT", "ARTIFACT"),
        help="Use . for an index rooted in a single checkout. Repeat for additional exports.",
    )
    args = parser.parse_args()
    try:
        print(json.dumps(bundle(args.directory, args.checkout), indent=2))
    except (ValueError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
