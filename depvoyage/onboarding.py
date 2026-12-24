"""Project setup shared by the CLI and local dashboard."""

import importlib
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from contextlib import closing
from pathlib import Path

from depvoyage import engine, folders
from depvoyage.json_util import unique

CLIENTS = {"claude": ".mcp.json", "cursor": ".cursor/mcp.json", "codex": ".codex/config.toml"}
LANGUAGES = {
    ".py": "Python",
    ".md": "Markdown",
    ".java": "Java",
    ".go": "Go",
    ".kt": "Kotlin",
    ".js": "JavaScript",
    ".mjs": "JavaScript",
    ".ts": "TypeScript",
    ".tsx": "TypeScript",
    ".yaml": "YAML",
    ".yml": "YAML",
    ".proto": "Protobuf",
}
GRAMMARS = {
    "JavaScript": "typescript",
    "Java": "java",
    "Go": "go",
    "TypeScript": "typescript",
    "Kotlin": "kotlin",
}


def root_for(value):
    root = (value or Path.cwd()).expanduser().resolve()
    if value is None:
        root = next((p for p in (root, *root.parents) if (p / ".git").exists()), root)
    if not root.is_dir() or root == root.parent:
        raise ValueError("Choose an existing project directory.")
    return root


def missing(languages):
    from importlib.util import find_spec

    for name in sorted(languages):
        if name in GRAMMARS and (
            not find_spec("tree_sitter") or not find_spec("tree_sitter_" + GRAMMARS[name])
        ):
            yield name
        if name == "YAML" and not find_spec("yaml"):
            yield name


def parsers(root, args, selection):
    def scanning(repo):
        print(f"Scanning repository {repo}", flush=True)

    skip = engine.SKIP.union(selection.get("exclude", ()))
    paths = engine.sources(root, skip=skip, on_repo=scanning, only=folders.selected(root, selection))
    languages = {LANGUAGES[p.suffix] for p in paths if p.suffix in LANGUAGES}
    print("Detected", ", ".join(sorted(languages)) or "no recognized language extensions")
    needed = list(missing(languages))
    if not needed:
        return
    print("Missing parsers for", ", ".join(needed))
    print("For full coverage install DepVoyage with the [languages] extra on Python 3.13 and refresh.")
    if args.parsers == "skip" or (
        args.parsers == "ask"
        and (
            args.yes
            or not sys.stdin.isatty()
            or input("Install optional language packages now? [y/N] ").lower() not in ("y", "yes")
        )
    ):
        return
    if sys.prefix == sys.base_prefix:
        raise ValueError("Use an isolated tool or virtual environment for parser installation.")
    from importlib.metadata import requires, PackageNotFoundError

    try:
        deps = [r.split(";")[0] for r in requires("depvoyage") or [] if 'extra == "languages"' in r]
    except PackageNotFoundError:
        deps = []
    if not deps:
        raise ValueError("Install the project with its [languages] extra first.")
    command = [sys.executable, "-I", "-m", "pip", "install"]
    if shutil.which("uv"):
        command = ["uv", "--no-config", "pip", "install", "--python", sys.executable]
    with tempfile.TemporaryDirectory() as tmp:
        subprocess.run([*command, "--only-binary=:all:", *deps], cwd=tmp, check=True)
    importlib.invalidate_caches()
    if list(missing(languages)):
        raise ValueError("Missing parser packages after installation. Check the Python environment.")


def server(path):
    checkout = Path(__file__).resolve().parents[1]
    launcher = checkout / "engine.py"
    args = (
        [str(launcher)]
        if (checkout / "pyproject.toml").is_file() and launcher.is_file()
        else ["-I", "-m", "depvoyage"]
    )
    return {"command": sys.executable, "args": [*args, "--db", str(path), "serve"]}


def probe(config):
    calls = [
        {
            "method": "initialize",
            "id": 1,
            "params": {
                "protocolVersion": "2025-06-18",
                "capabilities": {},
                "clientInfo": {"name": "doctor", "version": "1"},
            },
        },
        {"method": "notifications/initialized"},
        {"method": "tools/call", "id": 2, "params": {"name": "index_status", "arguments": {}}},
    ]
    data = "".join(json.dumps(dict(call, jsonrpc="2.0")) + "\n" for call in calls)
    output = subprocess.check_output([config["command"], *config["args"]], input=data, text=True, timeout=60)
    try:
        hello, reply = map(json.loads, output.splitlines())
        if hello["result"]["serverInfo"]["name"] != "depvoyage" or reply["result"].get("isError"):
            raise ValueError
        return json.loads(reply["result"]["content"][0]["text"])
    except (KeyError, ValueError, IndexError, TypeError) as exc:
        raise ValueError("MCP index_status failed. Run depvoyage refresh.") from exc


def configure(root, client, config, *, check_only=False):
    path = root / CLIENTS[client]
    if path.parent.is_symlink() or path.is_symlink() or (path.exists() and not path.is_file()):
        raise ValueError(f"Refusing unsafe configuration path {path}")
    original = path.read_text() if path.exists() else ""
    if client == "codex":
        addition = "\n[mcp_servers.depvoyage]\n" + "".join(
            f"{key} = {json.dumps(value, ensure_ascii=False)}\n" for key, value in config.items()
        )
        if original == addition:
            return path
        if original:
            try:
                import tomllib
            except ImportError:
                raise ValueError("Use Python 3.11+ to merge existing TOML or use connect --print.")
            data = tomllib.loads(original).get("mcp_servers", {})
        else:
            data = {}
    else:
        doc = json.loads(original, object_pairs_hook=unique) if original else {}
        if not isinstance(doc, dict):
            raise ValueError(f"Expected a JSON object in {path}")
        data = doc.setdefault("mcpServers", {})
    if not isinstance(data, dict):
        raise ValueError(f"Invalid server table in {path}")
    if "depvoyage" in data:
        if data["depvoyage"] != config:
            raise ValueError(f"Preserved conflicting entry in {path}. Review depvoyage connect --print.")
        return path
    if check_only:
        return None
    if client == "codex":
        body = original + addition
        if original:
            tomllib.loads(body)
    else:
        data["depvoyage"] = config
        body = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    path.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as tmp:
        tmp.write(body)
    try:
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)
    return path


def check_clients(root, config):
    found = False
    healthy = True
    for client in CLIENTS:
        try:
            path = configure(root, client, config, check_only=True)
        except (ValueError, OSError) as exc:
            print(f"Cannot verify {client} configuration: {exc}")
            healthy = False
        else:
            if path:
                found = True
                print(f"{client} project entry matches {path}. Verify index_status in the client.")
    if not found:
        print("No matching project entry found. Use depvoyage connect or check your custom client.")
    return healthy


def suggestions(db):
    questions = []
    for prefix, question in (
        ("route:", "What depends on"),
        ("topic:", "Who publishes or consumes"),
        ("field:", "What could break if I change"),
    ):
        row = db.execute(
            "SELECT dst FROM edges WHERE dst GLOB ? ORDER BY dst LIMIT 1", (prefix + "*",)
        ).fetchone()
        if row:
            questions.append((question + " " + row[0][len(prefix) :] + "?", row[0]))
    if not questions:
        row = db.execute("SELECT path FROM files WHERE error IS NULL ORDER BY path LIMIT 1").fetchone()
        if row:
            questions.append((f"What could break if I change {row[0]}?", row[0]))
    return questions


def upgrade():
    """Only upgrade the uv tool environment that owns this copy of DepVoyage."""
    prefix = Path(sys.prefix).resolve()
    if not (prefix / "uv-receipt.toml").is_file() or prefix not in Path(__file__).resolve().parents:
        raise ValueError(
            "Automatic upgrade requires a uv tool installation. "
            "Use your original installer (for example, pipx upgrade depvoyage) or update your checkout."
        )
    uv = shutil.which("uv")
    if not uv:
        raise ValueError("Cannot find uv on PATH. Restore uv and run uv tool upgrade depvoyage.")
    # A project's local uv configuration should not control a tool upgrade.
    command = [uv, "--no-config", "tool"]
    directory = subprocess.check_output([*command, "dir"], text=True).strip()
    if not directory or (Path(directory) / "depvoyage").resolve() != prefix:
        raise ValueError("This installation is outside the active uv tool directory. Check UV_TOOL_DIR.")
    subprocess.run([*command, "upgrade", "depvoyage"], check=True)


def register(actions):
    actions.add_parser(
        "upgrade",
        aliases=["update"],
        help="Upgrade this uv tool installation of DepVoyage",
        description="Run uv tool upgrade depvoyage for the current uv tool installation.",
    ).set_defaults(project_command=True)
    for name, help_text in (
        ("init", "Index a project and set up a coding agent"),
        ("refresh", "Update a dashboard index"),
        ("doctor", "Check index health and MCP"),
        ("connect", "Configure a project MCP client"),
        ("web", "Open the local dashboard"),
    ):
        cmd = actions.add_parser(name, help=help_text)
        cmd.add_argument("--home", type=Path, default=Path.home() / ".depvoyage/dashboard")
        if name == "connect":
            group = cmd.add_mutually_exclusive_group(required=True)
            group.add_argument("client", nargs="?", choices=CLIENTS)
            group.add_argument("--print", action="store_true")
            cmd.add_argument("--root", type=Path)
        else:
            cmd.add_argument("root", nargs="?", type=Path)
        if name == "init":
            cmd.add_argument("--client", choices=[*CLIENTS, "none"])
            scope = cmd.add_mutually_exclusive_group()
            scope.add_argument(
                "--all-folders",
                action="store_true",
                help="Reset folder choices to the full project with default skips",
            )
            scope.add_argument(
                "--only",
                action="append",
                metavar="FOLDER",
                help="Select a top-level folder or . for root files (repeatable)",
            )
            scope.add_argument(
                "--exclude",
                action="append",
                metavar="NAME",
                help="Skip this directory name at any depth (repeatable)",
            )
            scope.add_argument(
                "--repos-only",
                action="store_true",
                help="Index Git checkouts directly under the root or the root checkout itself",
            )
            scope.add_argument(
                "--reconfigure", action="store_true", help="Choose folders again interactively"
            )
            cmd.add_argument(
                "--yes", action="store_true", help="Skip prompts, install parsers only with --parsers install"
            )
            cmd.add_argument("--parsers", choices=["ask", "install", "skip"], default="ask")
        if name in ("init", "refresh"):
            cmd.add_argument("--watch", action="store_true", help="Refresh every 60 seconds until Ctrl+C")
        if name == "web":
            cmd.add_argument("--port", type=int, default=8765)
            cmd.add_argument("--no-browser", action="store_true")
        cmd.set_defaults(project_command=True)


def run(args):
    if args.action in ("upgrade", "update"):
        return upgrade()

    from depvoyage import web

    root = root_for(args.root)

    def indexing(repo):
        print(f"Indexing repository {repo}", flush=True)

    workspace = web.Workspace(args.home, demo=False, on_repo=indexing)
    key = next((k for k, v in workspace.repos.items() if v == str(root)), None)
    if args.action == "web":
        if args.root and not key:
            raise ValueError("Run depvoyage init for this directory first.")
        return web.start(args, key)
    if args.action == "init":
        print(f"Indexing {root} with searchable source stored in {workspace.home}", flush=True)
        selection = folders.choose(root, args, workspace.selection(key) if key else None)
        if "only" in selection:
            print("Including", ", ".join(repr(name) for name in selection["only"]), flush=True)
        if "exclude" in selection:
            print("Excluding", ", ".join(repr(name) for name in selection["exclude"]), flush=True)
        parsers(root, args, selection)
        key = workspace.add(root, selection)["key"]
    if not key:
        raise ValueError(f"No dashboard index for {root}. Run depvoyage init.")
    path = workspace.home / (key + ".sqlite")
    if args.action == "refresh":
        workspace.run("refresh", key)
    if not path.is_file():
        raise ValueError("Index missing. Run depvoyage refresh.")
    config = server(path)
    if args.action == "connect" and args.print:
        print(json.dumps({"mcpServers": {"depvoyage": config}}, indent=2))
        return
    status = probe(config)
    print(f"MCP index_status OK · Files {status['files']} · Parse errors {status['parse_errors']}")
    print("Last refresh", status["last_completed_refresh"], "Skipped", status["skipped"])
    for error in status["error_samples"][:3]:
        print(error)
    if args.action in ("init", "connect"):
        client = args.client
        if client is None and not args.yes and sys.stdin.isatty():
            client = input("Connect project MCP (claude/codex/cursor, Enter to skip)? ").strip()
            if client and client not in CLIENTS:
                raise ValueError("Unknown client. Run depvoyage connect --help.")
        if client and client != "none":
            print(
                "Configured", configure(root, client, config), "· Reload your agent and approve the server."
            )
        else:
            print("Connect with depvoyage connect {claude,codex,cursor} or depvoyage connect --print")
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        for question, _ in suggestions(db):
            print("Try", repr(question))
    if args.action == "doctor" and not check_clients(root, config):
        raise SystemExit(1)
    if not status["files"] or status["parse_errors"]:
        print("Incomplete coverage. Check supported inputs and parser packages before relying on results.")
        if args.action == "doctor":
            raise SystemExit(1)
    if args.action == "init":
        print("Open the dashboard with depvoyage web")
    if getattr(args, "watch", False):
        print("Refreshing every 60 seconds. Press Ctrl+C to stop.", flush=True)
        try:
            while True:
                time.sleep(60)
                workspace.run("refresh", key)
                print("Refreshed", root, flush=True)
        except KeyboardInterrupt:
            pass
