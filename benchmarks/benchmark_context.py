"""Score gold locations and review outcomes independently of the agent that produced them."""

import argparse
import json
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from time import perf_counter

from depvoyage import engine, graph
from depvoyage.publish_index import reader


def retrieve(db, cases, strategies):
    """Replay the same prompts, with no access to gold labels during ranking."""
    engine.require_current_index(db)
    db.execute("BEGIN")
    pins = dict(db.execute("SELECT prefix,head FROM revisions"))
    for case in cases:
        if any(pins.get(p) != head for p, head in case.get("revisions", {}).items()):
            raise ValueError("Case revisions do not match the replay index")
        for strategy in strategies:
            started_at = perf_counter()
            if strategy in ("guided", "auto", "auto-functions"):
                task = (
                    case["task"]
                    if case["task"] in ("coding", "incident", "review", "discovery")
                    else "coding"
                )
                answer = graph.run(
                    db,
                    "locate_code",
                    query=case["query"],
                    task=task if strategy == "guided" else "auto",
                    kind="functions" if strategy == "auto-functions" else "all",
                    limit=25,
                )
                pointers = answer["matches"]
            elif strategy in ("native", "combined", "native+repowise", "native+graphify"):
                answer = graph.run(db, "explore_dependencies", query=case["query"], mode=strategy, depth=1)
                pointers = answer["evidence"]
            else:
                answer = graph.run(db, "search_code", query=case["query"], strategy=strategy, limit=25)
                pointers = answer["matches"]
            files = {}
            functions = {}
            sites = {}
            for hit in pointers:
                path, line = hit["path"], hit["line"]
                files[path] = None
                if strategy == "auto-functions":
                    functions[path + "::" + hit["symbol"]] = None
                    sites[f"{path}::{hit['symbol']}@{line}"] = None
                    continue
                names = db.execute(
                    """SELECT name,start FROM regions WHERE path=? AND start<=? AND end>=?
                    AND kind IN ('function','method') AND name!='' ORDER BY start DESC,end,name""",
                    (path, line, line),
                )
                for name, start in names:
                    functions[path + "::" + name] = None
                    sites[f"{path}::{name}@{start}"] = None
            yield {
                "system": strategy,
                "task": case["task"],
                "ranked_files": list(files),
                "ranked_functions": list(functions),
                "ranked_function_sites": list(sites),
                **{k: case[k] for k in ("gold_files", "gold_functions", "gold_function_sites") if k in case},
                "latency_ms": (perf_counter() - started_at) * 1000,
                "truncated": answer["truncated"],
            }


def evaluate(cases, k=5):
    groups = defaultdict(list)
    for case in cases:
        groups[case["system"], case["task"]].append(case)
    results = []
    for (system, task), rows in sorted(groups.items()):
        result = {"system": system, "task": task, "count": len(rows)}
        for kind in ("files", "functions", "function_sites"):
            positives = [r for r in rows if r.get("gold_" + kind)]
            if positives:
                hits = sum(
                    r.get("completed", True) and set(r["gold_" + kind]) <= set(r["ranked_" + kind][:k])
                    for r in positives
                )
                result[kind + "@" + str(k)] = {"hits": hits, "total": len(positives)}
                result[kind + "_recall@" + str(k)] = sum(
                    len(set(r["gold_" + kind]) & set(r["ranked_" + kind][:k])) / len(set(r["gold_" + kind]))
                    if r.get("completed", True)
                    else 0.0
                    for r in positives
                ) / len(positives)
                result["any_" + kind + "@" + str(k)] = {
                    "hits": sum(
                        bool(
                            r.get("completed", True) and set(r["gold_" + kind]) & set(r["ranked_" + kind][:k])
                        )
                        for r in positives
                    ),
                    "total": len(positives),
                }
            labeled = [r for r in rows if "gold_" + kind in r and "ranked_" + kind in r]
            if labeled:
                exact = sum(
                    r.get("completed", True)
                    and (bool(r["gold_" + kind]) or not r.get("truncated"))
                    and set(r["gold_" + kind]) == set(r["ranked_" + kind][:k])
                    for r in labeled
                )
                result["exact_" + kind + "@" + str(k)] = {"hits": exact, "total": len(labeled)}
            controls = [r for r in labeled if not r["gold_" + kind]]
            if controls:
                abstained = sum(
                    r.get("completed", True) and not r["ranked_" + kind] and not r.get("truncated")
                    for r in controls
                )
                result[kind + "_abstentions"] = {"hits": abstained, "total": len(controls)}
        for key in ("success", "tokens", "latency_ms", "cost"):
            values = [r[key] for r in rows if key in r]
            if values:
                result[key] = sum(values) / len(values)
        if any("truncated" in row for row in rows):
            result["truncated_queries"] = sum(bool(row.get("truncated")) for row in rows)
        reviewed = [r for r in rows if "comments" in r]
        if reviewed:
            clean = [r for r in reviewed if r.get("clean")]
            result["false_alarms"] = {"hits": sum(bool(r["comments"]) for r in clean), "total": len(clean)}
            result["comments_per_review"] = sum(len(r["comments"]) for r in reviewed) / len(reviewed)
            categories = defaultdict(list)
            for r in reviewed:
                for c in r["comments"]:
                    categories[c["category"]].append(c)
            result["categories"] = {}
            for category, comments in categories.items():
                measures = {}
                for key in ("correct", "useful", "addressed", "outdated", "resolved"):
                    values = [c[key] for c in comments if type(c.get(key)) is bool]
                    if values:
                        measures[key] = {"hits": sum(values), "total": len(values)}
                result["categories"][category] = measures
        results.append(result)
    return results


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--k", type=int, default=5)
    parser.add_argument("--db", type=Path)
    parser.add_argument(
        "--strategy",
        action="append",
        choices=(
            "guided",
            "auto",
            "auto-functions",
            "literal",
            "bm25",
            "semantic",
            "hybrid",
            "rerank",
            "native",
            "combined",
            "native+graphify",
            "native+repowise",
        ),
    )
    args = parser.parse_args()
    if args.k < 1:
        parser.error("k must be positive")
    cases = json.loads(args.cases.read_bytes())
    if args.db:
        with closing(reader(args.db)) as db:
            cases = list(retrieve(db, cases, args.strategy or ["literal", "bm25", "native"]))
    elif args.strategy:
        parser.error("--strategy requires --db")
    print(json.dumps(evaluate(cases, args.k), indent=2))
