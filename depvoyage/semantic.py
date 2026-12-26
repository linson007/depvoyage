"""Opt-in offline retrieval over authorized capability and integration labels."""

import argparse
import hashlib
import os
import re
from functools import lru_cache
from pathlib import Path
from urllib.request import urlopen

REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
MODEL = "sentence-transformers/all-MiniLM-L6-v2"
FILES = {
    "onnx/model_quint8_avx2.onnx": "b941bf19f1f1283680f449fa6a7336bb5600bdcd5f84d10ddc5cd72218a0fd21",
    "tokenizer.json": "be50c3628f2bf5bb5e3a7f17b1f74611b2561a3a27eeab05e5aa30f411572037",
}
_ROOT = Path(__file__).resolve().parents[1]
_DEFAULT = (
    _ROOT / ".depvoyage" if (_ROOT / "pyproject.toml").is_file() else Path.home() / ".cache" / "depvoyage"
)
DIRECTORY = Path(os.environ.get("DEPVOYAGE_CACHE", _DEFAULT)) / "minilm"


class Unavailable(ValueError):
    """The local runtime or offline artifacts are missing."""


def artifacts(download=False):
    for key, digest in FILES.items():
        path = DIRECTORY / Path(key).name
        if download and not path.exists():
            DIRECTORY.mkdir(mode=0o700, parents=True, exist_ok=True)
            with urlopen(f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{key}", timeout=120) as response:
                data = response.read(32 * 1024 * 1024)
        else:
            data = path.read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError("Unexpected semantic model checksum")
        if download and not path.exists():
            with path.open("xb") as dest:
                dest.write(data)
        yield data


@lru_cache(maxsize=1)
def model():
    try:
        import numpy as np
        import onnxruntime as ort
        from tokenizers import Tokenizer

        weights, tokenizer_bytes = artifacts()
        tokenizer = Tokenizer.from_str(tokenizer_bytes.decode())
        tokenizer.enable_truncation(max_length=128)
        tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        session = ort.InferenceSession(weights, sess_options=options, providers=["CPUExecutionProvider"])
        return np, tokenizer, session
    except (ImportError, OSError) as exc:
        raise Unavailable(
            "Install requirements/semantic.txt and run python -m depvoyage.semantic fetch"
        ) from exc


def encode(texts):
    np, tokenizer, session = model()
    tokens = tokenizer.encode_batch(texts)
    inputs = {
        name: np.array([getattr(t, attr) for t in tokens], dtype=np.int64)
        for name, attr in (
            ("input_ids", "ids"),
            ("attention_mask", "attention_mask"),
            ("token_type_ids", "type_ids"),
        )
    }
    hidden = session.run(["last_hidden_state"], inputs)[0]
    pooled = (hidden * inputs["attention_mask"][:, :, None]).sum(axis=1)
    return (pooled / np.maximum(np.linalg.norm(pooled, axis=1, keepdims=True), 1e-9)).astype("<f4")


def scored(rows, query):
    """Score a visible SQLite cursor exactly, retaining at most one batch of vectors."""
    np, _, _ = model()
    query = np.asarray(query, dtype="<f4")
    while batch := rows.fetchmany(1024):
        if any(len(row[-1]) != query.size * 4 for row in batch):
            raise ValueError("Incompatible semantic vector. Rebuild the index with --semantic.")
        data = b"".join(row[-1] for row in batch)
        vectors = np.frombuffer(data, dtype="<f4").reshape(len(batch), query.size)
        # Avoid dispatching thousands of tiny dot products or starting a BLAS thread pool.
        for row, score in zip(batch, np.einsum("ij,j->i", vectors, query)):
            yield float(score), row[:-1]


def labels(src, rel, dst):
    for node in (src, dst):
        kind, _, name = node.partition(":")
        if kind in ("capability", "alias", "topic", "route", "service"):
            yield node, name
    if (rel in ("handles", "publishes", "consumes") or rel.startswith("calls_")) and src.startswith(
        ("python:", "java:", "typescript:", "go:")
    ):
        yield src, src.rsplit(".", 1)[-1]


def record(db, path, src, rel, dst, line):
    for node, name in labels(src, rel, dst):
        label = re.sub(r"[^\w]+|_+", " ", re.sub(r"([a-z])([A-Z])", r"\1 \2", name)).strip().lower()
        if label:
            db.execute(
                "INSERT OR IGNORE INTO concepts(path,node,label,line) VALUES(?,?,?,?)",
                (path, node, label[:256], line),
            )


def build(db):
    model()
    count = 0
    while True:
        batch = db.execute("SELECT DISTINCT label FROM concepts WHERE vector IS NULL LIMIT 64").fetchall()
        if not batch:
            break
        vectors = encode([r[0] for r in batch])
        db.executemany(
            "UPDATE concepts SET vector=? WHERE label=? AND vector IS NULL",
            ((v.tobytes(), r[0]) for v, r in zip(vectors, batch)),
        )
        count += len(batch)
    return count


def discover(db, intent):
    if not db.execute("SELECT 1 FROM concepts WHERE vector IS NOT NULL LIMIT 1").fetchone():
        raise ValueError("No visible semantic vectors. Index with --semantic first.")
    query = encode([intent])[0]
    rows = db.execute("""SELECT node,label,path,line,digest,vector FROM concepts JOIN files USING(path)
                         WHERE vector IS NOT NULL ORDER BY node,path""")
    best = []
    for score, (node, label, path, line, digest) in scored(rows, query):
        if score < 0.25:
            continue
        previous = next((match for match in best if match["node"] == node), None)
        if previous:
            if previous["score"] >= score:
                continue
            best.remove(previous)
        best.append(
            {"node": node, "label": label, "score": score, "path": path, "line": line, "digest": digest}
        )
        best.sort(key=lambda hit: (-hit["score"], hit["node"]))
        del best[5:]
    for hit in best:
        hit["score"] = round(hit["score"], 4)
    return {
        "matches": best,
        "model": MODEL,
        "scope": "Similarity only. Verify the cited fact before following a candidate.",
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["fetch"])
    parser.parse_args()
    list(artifacts(download=True))
    print(f"Verified {MODEL} at {REVISION}")
