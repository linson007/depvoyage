"""Stream new gateway audit records to a log collector. Resume from a private cursor."""

import argparse
import json
import os
import sys
import time
from pathlib import Path

from depvoyage.gateway import check_file


def segments(path):
    """Rotated files carry a nanosecond suffix, so names sort by age."""
    prefix = path.name + "."
    rotated = [
        p for p in path.parent.iterdir() if p.name.startswith(prefix) and p.name[len(prefix) :].isdigit()
    ]
    return sorted(rotated, key=lambda p: int(p.name[len(prefix) :])) + ([path] if path.exists() else [])


def cef(event):
    def escape(value):
        return str(value).replace("\\", "\\\\").replace("=", "\\=").replace("\n", " ")

    severity = {"ok": 1, "error": 5}.get(event.get("outcome"), 7)
    fields = {
        "rt": event.get("at"),
        "suid": event.get("caller_id") or event.get("uid"),
        "act": event.get("tool") or event.get("method"),
        "outcome": event.get("outcome"),
        "reason": event.get("reason"),
        "cn1": event.get("duration_ms"),
    }
    body = " ".join(f"{key}={escape(value)}" for key, value in fields.items() if value is not None)
    return f"CEF:0|DepVoyage|Gateway|1|{escape(event.get('outcome'))}|MCP request|{severity}|{body}"


def export(path, cursor, write, style="jsonl"):
    """Emit complete records once. Follow a file across rotation by inode."""
    state = json.loads(cursor.read_text()) if cursor.exists() else {"inode": None, "offset": 0}
    files = segments(path)
    inodes = [p.stat().st_ino for p in files]
    if state["inode"] in inodes:
        files = files[inodes.index(state["inode"]) :]
    elif state["inode"] is not None:
        write(json.dumps({"warning": "audit segment missing before export"}))
        state = {"inode": None, "offset": 0}
    count = 0
    for file in files:
        with file.open("rb") as handle:
            info = os.fstat(handle.fileno())
            check_file(info, private=True)
            offset = state["offset"] if info.st_ino == state["inode"] else 0
            handle.seek(offset)
            for line in handle:
                if not line.endswith(b"\n"):
                    break
                event = json.loads(line)
                write(cef(event) if style == "cef" else json.dumps(event, separators=(",", ":")))
                offset += len(line)
                count += 1
        state = {"inode": info.st_ino, "offset": offset}
    pending = cursor.with_name(cursor.name + ".tmp")
    fd = os.open(pending, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(state, handle)
    pending.replace(cursor)
    return count


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--audit", type=Path, required=True)
    parser.add_argument("--cursor", type=Path, required=True)
    parser.add_argument("--format", choices=["jsonl", "cef"], default="jsonl")
    parser.add_argument("--interval", type=int, default=0)
    args = parser.parse_args()
    while True:
        export(args.audit, args.cursor, lambda line: print(line, flush=True), args.format)
        if not args.interval:
            return 0
        time.sleep(args.interval)


if __name__ == "__main__":
    sys.exit(main())
