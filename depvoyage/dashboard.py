"""Build a portable, scoped impact report without opening a network listener."""

import argparse
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from depvoyage import graph
from depvoyage.providers import KnowledgeProvider


def report(db, requirement, conditions, capability=None):
    data = {"generated": datetime.now(timezone.utc).isoformat(timespec="seconds"), "plans": {}}
    for mode in ("combined", "native", "native+graphify", "native+repowise"):
        provider = KnowledgeProvider(db, mode)
        args = {"requirement": requirement, "conditions": conditions}
        if capability:
            args["capability"] = capability
        plan = provider.impact(**args)
        for citation in plan["evidence"]:
            citation.update(provider.evidence(citation))
        data["plans"][mode] = plan
    template = Path(__file__).with_name("dashboard.html").read_text(encoding="utf8")
    payload = (
        json.dumps(data, ensure_ascii=True)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
    )
    return template.replace("__PAYLOAD__", payload)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, required=True)
    parser.add_argument("--allow", action="append")
    parser.add_argument("--conditions", action="append", default=[])
    parser.add_argument("--capability")
    parser.add_argument("requirement")
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        db = sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            graph.restrict(db, args.allow)
            db.execute("BEGIN")
            html = report(db, args.requirement, args.conditions, args.capability)
        finally:
            db.close()
        args.output.touch(mode=0o600, exist_ok=False)
        args.output.write_text(html, encoding="utf8")
        print(args.output.resolve())
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
