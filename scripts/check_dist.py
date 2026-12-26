"""Check release contents and smoke-test a wheel without importing the source checkout."""

import json
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import venv
import zipfile
from pathlib import Path


def check(directory):
    (wheel,) = directory.glob("*.whl")
    (source,) = directory.glob("*.tar.gz")
    with tarfile.open(source) as archive:
        files = {name.partition("/")[2] for name in archive.getnames()}
        for name in (
            "setup.md",
            "tests/__init__.py",
            "tests/support.py",
            "tests/mcp-v1.json",
            "benchmarks/benchmark_review_labels.py",
            "benchmarks/incidents.json",
            "example/partners/guide.md",
            "demo/warehouse/release.py",
            "examples/catalog/mapping.json",
            "requirements/identity.txt",
            "requirements/postgres.txt",
            "examples/ci/publish-facts.yml",
            "deploy/helm/depvoyage/templates/query.yaml",
            "SECURITY.md",
            "CONTRIBUTING.md",
        ):
            if name not in files:
                raise ValueError(f"Missing from source archive: {name}")
    with zipfile.ZipFile(wheel) as archive:
        for name in archive.namelist():
            if not name.startswith("depvoyage/") and ".dist-info/" not in name:
                raise ValueError(f"Unexpected wheel entry: {name}")
        files.update(archive.namelist())
    for name in files:
        if (
            set(Path(name).parts) & {".depvoyage", ".agents", ".codex", "node_modules", "__pycache__"}
            or ".sqlite" in name
        ):
            raise ValueError(f"Unexpected local state: {name}")

    with tempfile.TemporaryDirectory() as temp:
        root = Path(temp)
        # A copied macOS standalone executable can no longer resolve its
        # interpreter-relative libpython. Match the platform's venv CLI.
        venv.create(root / "env", with_pip=True, symlinks=sys.platform == "darwin")
        binary = root / "env/bin"
        env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}

        def run(*argv, data=None):
            return subprocess.run(
                [str(binary / argv[0]), *argv[1:]],
                cwd=root,
                env=env,
                input=data,
                text=True,
                stdout=subprocess.PIPE,
                check=True,
                timeout=60,
            ).stdout

        run("python", "-I", "-m", "pip", "install", "--no-index", "--no-deps", str(wheel.resolve()))
        run(
            "python",
            "-I",
            "-c",
            """
from importlib.resources import files
from importlib.metadata import version
import depvoyage
assert depvoyage.__version__ == version('depvoyage')
for asset in ('web.html', 'web.css', 'web.js', 'web.review.js', 'web.tasks.js', 'web.portal.js', 'web.portal.html', 'sample.jsonl', 'sample.incident.jsonl', 'dashboard.html', 'compiler/analyze.cjs', 'compiler/AnalyzeJava.java',
              'compiler/analyze_go.go', 'compiler/package-lock.json', 'compiler/package.json'):
    assert files('depvoyage').joinpath(asset).is_file(), asset
""",
        )
        commands = (
            "depvoyage",
            "depvoyage-web",
            "depvoyage-sync",
            "depvoyage-gateway",
            "depvoyage-hub",
            "depvoyage-pr",
            "depvoyage-governance",
        )
        for cmd in commands:
            run(cmd, "--help")
        run("python", "-I", "-m", "depvoyage.providers", "--help")
        fixture = root / "example"
        shutil.copytree(Path(__file__).resolve().parents[1] / "example", fixture)
        run("depvoyage", "init", "example", "--home", "state", "--yes", "--client", "codex")
        run("depvoyage", "refresh", "example", "--home", "state")
        run("depvoyage", "doctor", "example", "--home", "state")
        config = json.loads(run("depvoyage", "connect", "--root", "example", "--home", "state", "--print"))
        assert config["mcpServers"]["depvoyage"]["args"][-1] == "serve"
        for expected in (4, 0):
            result = json.loads(run("depvoyage", "--db", "check.sqlite", "index", "example"))
            if result["errors"] or result["reindexed"] != expected:
                raise ValueError(result)
        result = run(
            "depvoyage-pr", "check.sqlite", "check.sqlite", "--graph", "check.sqlite", "--junit", "gate.xml"
        )
        if "No gate flags" not in result or 'failures="0"' not in (root / "gate.xml").read_text():
            raise ValueError("Installed PR checks differ from the unchanged fixture")
        shutil.rmtree(fixture)
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "analyze_impact", "arguments": {"intent": "partial order cancellation"}},
        }
        reply = json.loads(run("depvoyage", "--db", "check.sqlite", "serve", data=json.dumps(request) + "\n"))
        impact = json.loads(reply["result"]["content"][0]["text"])
        if sum(f["relation"] == "consumes" for f in impact["evidence"]) != 2:
            raise ValueError("Missing consumers in installed wheel")
        request["params"] = {"name": "review_change", "arguments": {"paths": ["orders/api.py"]}}
        reply = json.loads(
            run("depvoyage", "--db", "check.sqlite", "serve", "--compact", data=json.dumps(request) + "\n")
        )
        report = json.loads(reply["result"]["content"][0]["text"])
        cli = json.loads(run("depvoyage", "--db", "check.sqlite", "review_change", "orders/api.py"))
        for result in (cli, report):
            for part in (result, result["impact"]):
                assert part["snapshot_info"].pop("analyzed_at")
        if report != cli or report["impact"]["totals"]["services"] != 2:
            raise ValueError("Installed CLI and compact MCP review disagree")
        if not all(row["evidence"][0]["digest"] for row in report["impact"]["groups"]):
            raise ValueError("Missing review citations in installed wheel")
        print(f"Verified {wheel.name} and {source.name}")


if __name__ == "__main__":
    check(Path(sys.argv[1] if len(sys.argv) > 1 else "dist"))
