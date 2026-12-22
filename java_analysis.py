"""Run the JDK helper with base64 framed UTF-8 source records."""

import subprocess
from base64 import b64decode, b64encode
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPT = Path(__file__).resolve().with_name("compiler") / "AnalyzeJava.java"


def compile_files(files, *, diagnostics=None):
    sources = {}
    for path, data in files.items():
        try:
            sources[path] = data.decode().replace("\r\n", "\n").replace("\r", "\n").encode()
        except UnicodeError:
            continue
    payload = b"".join(
        b64encode(path.encode()) + b"\t" + b64encode(body) + b"\n"
        for path, body in sorted(sources.items())
        if not path.endswith("/module-info.java")
    )
    result = defaultdict(list)
    if not payload:
        return result
    with TemporaryDirectory() as temp:
        output = subprocess.run(
            ["java", "--class-path", temp, str(SCRIPT)],
            cwd=temp,
            input=payload,
            stdout=subprocess.PIPE,
            check=True,
            timeout=120,
        ).stdout
    # A per-unit gaps record terminates its bounded sequence of site records.
    samples = []
    for record in output.splitlines():
        if record.startswith(b"site\t"):
            _, line, column, reason, name = record.split(b"\t")
            samples.append({
                "line": int(line),
                "column": int(column),
                "reason": reason.decode(),
                "name": b64decode(name).decode() or None,
            })
            continue
        if record.startswith(b"gaps\t"):
            _, file, count = record.split(b"\t")
            path = b64decode(file).decode()
            if path not in sources or len(samples) != min(25, int(count)):
                raise ValueError("Unexpected Java diagnostics")
            if diagnostics is not None:
                diagnostics[path] = {"count": int(count), "samples": samples}
            samples = []
            continue
        file, src, relation, dst, line = record.split(b"\t")
        path = b64decode(file).decode()
        if path not in files or not relation.startswith(b"java_") or int(line) < 1:
            raise ValueError("Unexpected Java compiler output")
        result[path].append((b64decode(src).decode(), relation.decode(), b64decode(dst).decode(), int(line)))
    return result
