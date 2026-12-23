"""Score a small fixed set of third-party Python call sites without importing their code."""

import json
import shutil
import sqlite3
from contextlib import closing
from importlib.metadata import distribution
from pathlib import Path
from tempfile import TemporaryDirectory

from benchmarks.benchmark_holdout import score
from depvoyage import engine


def run():
    labels = json.loads(Path(__file__).with_name("fresh_sites.json").read_text())
    results = {}
    for package, spec in labels.items():
        artifact = distribution(package)
        if artifact.version != spec["version"]:
            raise ValueError(f"Install {package}=={spec['version']}")
        with TemporaryDirectory() as temp, closing(sqlite3.connect(":memory:")) as db:
            root = Path(temp)
            shutil.copytree(
                artifact.locate_file(package), root / package, ignore=shutil.ignore_patterns("__pycache__")
            )
            report = engine.index(db, root)
            results[package] = dict(score(db, spec["sites"]), errors=report["errors"])
    return results


if __name__ == "__main__":
    print(json.dumps(run(), indent=2))
