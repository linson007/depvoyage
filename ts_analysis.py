"""Run the optional TypeScript compiler in isolated top-level access scopes."""

import json
import subprocess
from collections import defaultdict
from pathlib import Path

SCRIPT = Path(__file__).with_name("compiler") / "analyze.cjs"


def unit(path):
    return path.partition("/")[0] if "/" in path else ""


def compile_files(files):
    """Compile one scope in memory. Keep the source snapshot out of SQLite."""
    sources = {}
    for path, data in files.items():
        try:
            sources[path] = data.decode().replace("\r\n", "\n").replace("\r", "\n")
        except UnicodeError:
            continue  # The standard parser records the decoding failure.
    result = defaultdict(list)
    if sources:
        output = subprocess.run(
            ["node", str(SCRIPT)],
            input=json.dumps(sources).encode(),
            stdout=subprocess.PIPE,
            check=True,
            timeout=120,
        ).stdout
        for path, src, rel, dst, line in json.loads(output):
            if path not in sources or not rel.startswith("ts_"):
                raise ValueError("Unexpected compiler output")
            result[path].append((src, rel, dst, line))
    return result
