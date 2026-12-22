"""Run the optional TypeScript compiler in isolated top-level access scopes."""

import json
import subprocess
from collections import defaultdict
from pathlib import Path

SCRIPT = Path(__file__).with_name("compiler") / "analyze.cjs"


def compile_files(files, *, diagnostics=None):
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
        report = json.loads(output)
        for path, gaps in report["unresolved"]:
            if path not in sources or not 0 < len(gaps["samples"]) <= min(25, gaps["count"]):
                raise ValueError("Unexpected compiler diagnostics")
            if diagnostics is not None:
                diagnostics[path] = gaps
        for path, src, rel, dst, line in report["edges"]:
            if path not in sources or not rel.startswith("ts_"):
                raise ValueError("Unexpected compiler output")
            result[path].append((src, rel, dst, line))
    return result
