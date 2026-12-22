"""Run the bundled Go helper outside the target project's build environment."""

import json
import os
import subprocess
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPT = Path(__file__).resolve().with_name("compiler") / "analyze_go.go"


def compile_files(files):
    result = defaultdict(list)
    if not files:
        return result
    sources = {}
    for path, data in files.items():
        try:
            sources[path] = data.decode()
        except UnicodeError:
            continue
    env = dict(
        os.environ,
        GO111MODULE="off",
        GOWORK="off",
        GOTOOLCHAIN="local",
        GOPROXY="off",
        CGO_ENABLED="0",
        GOFLAGS="",
        GOENV="off",
    )
    with TemporaryDirectory() as temp:
        rows = subprocess.run(
            ["go", "run", str(SCRIPT)],
            env=env,
            cwd=temp,
            input=json.dumps(sources).encode(),
            stdout=subprocess.PIPE,
            check=True,
            timeout=120,
        ).stdout
    for path, src, rel, dst, line in json.loads(rows):
        if path not in sources or not rel.startswith("go_") or line < 1:
            raise ValueError("Unexpected compiler output")
        result[path].append((src, rel, dst, line))
    return result
