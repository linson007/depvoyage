"""Compare exact cosine, random-hyperplane LSH and a held-out linear reranker offline."""

import argparse
import json
import re
from collections import defaultdict
from contextlib import closing
from pathlib import Path
from time import perf_counter

from depvoyage import engine, graph, semantic
from depvoyage.publish_index import reader


def experiment(db, cases, k=5):
    np, _, _ = semantic.model()
    engine.require_current_index(db)
    db.execute("BEGIN")
    pins = dict(db.execute("SELECT prefix,head FROM revisions"))
    if len(cases) < 3 or len({c["query"] for c in cases}) != len(cases) or k < 1:
        raise ValueError("Need three or more distinct queries and positive k")
    if any(any(pins.get(p) != h for p, h in c.get("revisions", {}).items()) for c in cases):
        raise ValueError("Mismatched revisions")
    # Build only from rows visible in this transaction. No shared cache or serialized vectors.
    rows = list(
        db.execute("""SELECT path,start,vector FROM chunks JOIN files USING(path)
                      WHERE vector IS NOT NULL ORDER BY path,start""")
    )
    if not rows:
        raise ValueError("Index with --code --semantic first")
    paths = {r[0] for r in rows}
    if any(set(c["gold_files"]) - paths for c in cases):
        raise ValueError("Gold files missing from visible index")
    vectors = np.stack([np.frombuffer(v, dtype="<f4") for _, _, v in rows])
    start = perf_counter()
    planes = np.random.default_rng(17).normal(size=(vectors.shape[1], 8 * 8)).astype("f")
    buckets = defaultdict(list)
    for i, keys in enumerate(np.packbits(vectors @ planes >= 0, axis=1)):
        for key in enumerate(keys):
            buckets[key].append(i)
    metrics = dict(chunks=len(rows), build_ms=(perf_counter() - start) * 1000, cases=len(cases))
    exact_time = approx_time = recall = fraction = 0
    samples = []
    for case in cases:
        query = case["query"]
        v = semantic.encode([query])[0]
        start = perf_counter()
        scores = vectors @ v
        top = np.argsort(-scores, kind="stable")[:k]
        exact_time += perf_counter() - start
        start = perf_counter()
        ids = sorted({i for key in enumerate(np.packbits(v @ planes >= 0)) for i in buckets.get(key, ())})
        approximate = [ids[i] for i in np.argsort(-(vectors[ids] @ v), kind="stable")[:k]]
        approx_time += perf_counter() - start
        recall += len(set(top) & set(approximate)) / len(top)
        fraction += len(ids) / len(rows)
        candidates = graph.run(db, "search_code", query=query, strategy="hybrid", limit=20)["matches"]
        terms = set(re.findall(r"\w+", query.lower()))
        features = {}
        for rank, hit in enumerate(candidates):
            path = hit["path"]
            if path in features:
                continue
            words = set(re.findall(r"\w+", path.lower()))
            features[path] = [
                1,
                1 / (rank + 1),
                len(terms & words) / max(len(terms), 1),
                max(float(scores[i]) for i, r in enumerate(rows) if r[0] == path),
            ]
        samples.append((features, set(case["gold_files"])))
    n = len(samples)
    metrics.update(
        ann_chunk_recall=recall / n,
        mean_fraction_scored=fraction / n,
        exact_ms=1000 * exact_time / n,
        ann_ms=1000 * approx_time / n,
    )
    # Leave one whole question out. Never train on the labels of the evaluated question.
    baseline = learned = eligible = 0
    for held, (candidates, gold) in enumerate(samples):
        if not gold:
            continue
        train = [
            (x, float(p in targets))
            for j, (items, targets) in enumerate(samples)
            if j != held
            for p, x in items.items()
        ]
        if len({y for _, y in train}) != 2:
            continue
        x, y = map(np.array, zip(*train))
        weights = np.linalg.solve(x.T @ x + 0.1 * np.eye(x.shape[1]), x.T @ y)
        ranked = sorted(candidates, key=lambda p: candidates[p] @ weights, reverse=True)
        eligible += 1
        baseline += gold <= set(list(candidates)[:k])
        learned += gold <= set(ranked[:k])
    metrics.update(
        k=k, eligible_positive_queries=eligible, hybrid_file_hits=baseline, learned_file_hits=learned
    )
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("db", type=Path)
    parser.add_argument("cases", type=Path)
    parser.add_argument("--allow", action="append")
    parser.add_argument("--k", type=int, default=5)
    args = parser.parse_args()
    with closing(reader(args.db)) as db:
        graph.restrict(db, args.allow)
        print(json.dumps(experiment(db, json.loads(args.cases.read_bytes()), args.k), indent=2))
