"""Build the public dashboard from a fresh, isolated Commerce workspace."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage.web import Workspace


def snapshot(home):
    workspace = Workspace(home)

    def read(action, **args):
        result = workspace.run(action, args=args)
        if isinstance(result, dict) and result.get("next_offset") is not None:
            raise ValueError(f"Demo exceeds one page for {action}")
        return result

    summary = read("summary")
    del summary["mcp"]
    files = read("list_files", limit=25)["files"]
    reviews = {}
    for file in files:
        path = file["path"]
        review = read("file_review", path=path)
        del review["cli"]
        reviews[path] = review

    links = read("links")
    nodes = {row[field] for row in links for field in ("source", "target")}
    symbols = read("list_symbols", limit=25)["items"]
    nodes.update(node for item in symbols for node in item["candidates"])
    services = read("list_services")["services"]
    sections = ("health", "debt", "changes", "architecture", "folders", "guide")
    return {
        "summary": summary,
        "links": links,
        "api": read("api"),
        "files": files,
        "reviews": reviews,
        "symbols": symbols,
        "nodes": {node: read("expand_node", node=node) for node in sorted(nodes)},
        "services": services,
        "maps": {s["root"]: read("service_map", root=s["root"]) for s in services},
        "reports": {s: read("workspace_report", section=s, limit=20) for s in sections},
        "incidents": [
            read("diagnose_incident", trace=t["trace"], environment=t["environment"])
            for t in summary["traces"]
        ],
        "plans": [
            read("plan_business_change", requirement="Allow partial order cancellation", conditions=conditions)
            for conditions in (["paid", "before_dispatch"], ["paid"], [])
        ],
        "changes": [
            {
                "paths": paths,
                "result": read("impact_summary", paths=paths, limit=10),
                "draft": read("change_review", paths=paths),
            }
            for paths in [[p] for p in reviews] + [["orders/api.py", "shipping/listener.py"]]
        ],
    }


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        data = json.dumps(snapshot(Path(directory)), separators=(",", ":"))
        if directory in data or str(Path.home()) + "/" in data:
            raise ValueError("Unexpected local path in public demo")
        print(data)
