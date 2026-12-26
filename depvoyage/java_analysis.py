"""Run the JDK helper with base64 framed UTF-8 source records."""

import subprocess
from base64 import b64decode, b64encode
from collections import defaultdict
from pathlib import Path
from tempfile import TemporaryDirectory

SCRIPT = Path(__file__).resolve().with_name("compiler") / "AnalyzeJava.java"


def source_groups(groups):
    """Map explicitly grouped source roots to a canonical member inside one ACL boundary."""
    mapping = {}
    for group in groups:
        roots = group.split(",")
        if len(roots) < 2 or len({root.partition("/")[0] for root in roots}) != 1:
            raise ValueError("Group at least two Java source sets under one top-level directory")
        for root in roots:
            parts = root.split("/")
            if (
                len(parts) < 3
                or parts[-3] != "src"
                or parts[-1] != "java"
                or any(p in ("", ".", "..") for p in parts)
                or root in mapping
            ):
                raise ValueError(f"Invalid or repeated Java source set: {root}")
            mapping[root] = min(roots)
    return mapping


def compile_files(files, *, diagnostics=None, helper=None):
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
        command = ["java", "--class-path", temp, str(SCRIPT)]
        if helper is not None:
            # Compile only the bundled analyzer once per refresh. Each batch still
            # runs in a fresh VM with an empty application class/source path.
            if not (Path(helper) / "AnalyzeJava.class").exists():
                subprocess.run(
                    ["javac", "-proc:none", "-classpath", temp, "-d", helper, str(SCRIPT)],
                    cwd=temp,
                    check=True,
                    timeout=120,
                )
            command = ["java", "-cp", helper, "AnalyzeJava"]
        output = subprocess.run(
            command,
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
            samples.append(
                {
                    "line": int(line),
                    "column": int(column),
                    "reason": reason.decode(),
                    "name": b64decode(name).decode() or None,
                }
            )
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
