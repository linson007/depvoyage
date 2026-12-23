"""Prepare and consume revision-bound OpenAPI JSON generated in a separate CI build."""

import argparse
import hashlib
import json
import re
from pathlib import Path

from depvoyage.json_util import unique


def refresh(db, bundle):
    from depvoyage import engine

    previous = dict(db.execute("SELECT path,digest FROM spring_specs JOIN files USING(path)"))
    if bundle is None:
        records = []
    else:
        records = json.loads(bundle.read_bytes(), object_pairs_hook=unique)
        if not isinstance(records, list) or not records:
            raise ValueError("Expected a nonempty Springdoc bundle")
    heads = dict(db.execute("SELECT prefix,head FROM revisions"))
    current = set()
    changes = 0
    for record in records:
        service = record["service"]
        prefix = record.get("prefix", "")
        if prefix not in heads or heads[prefix] != record["commit"]:
            raise ValueError("Generated spec does not match indexed Git revision")
        if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,99}", service):
            raise ValueError("Expected a simple service ID")
        path = prefix + "@springdoc/" + service + "/openapi.json"
        spec = record["spec"]
        if (
            path in current
            or not str(spec.get("openapi", "")).startswith("3.")
            or not isinstance(spec.get("paths"), dict)
        ):
            raise ValueError("Expected a unique OpenAPI 3 document")
        current.add(path)
        data = json.dumps(spec, indent=2, allow_nan=False, ensure_ascii=False).encode()
        digest = hashlib.sha256(data).hexdigest()
        if previous.pop(path, None) == digest:
            continue
        engine.store_file(db, path, data, digest)
        if db.execute("SELECT error FROM files WHERE path=?", (path,)).fetchone() != (None,):
            raise ValueError("Springdoc extraction failed. Check the spec and YAML parser.")
        db.execute("INSERT OR REPLACE INTO spring_specs(path,body) VALUES(?,?)", (path, data))
        changes += 1
    for path in previous:
        engine.clear(db, path)
    return changes, len(previous)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--commit", required=True)
    parser.add_argument("--service", required=True)
    parser.add_argument("--prefix", default="")
    parser.add_argument("spec", type=Path)
    args = parser.parse_args()
    spec = json.loads(args.spec.read_bytes(), object_pairs_hook=unique)
    print(
        json.dumps(
            [{"commit": args.commit, "service": args.service, "prefix": args.prefix, "spec": spec}],
            allow_nan=False,
        )
    )


if __name__ == "__main__":
    main()
