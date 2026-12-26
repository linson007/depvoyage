"""Private, single-user dashboard. Shares managed indexes with project commands."""

import argparse
import fcntl
import json
import logging
import os
import secrets
import shlex
import sqlite3
import subprocess
import threading
import webbrowser
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import (
    dashboard_browse,
    dashboard_catalog,
    dashboard_search,
    dashboard_views,
    engine,
    evidence,
    folders,
    graph,
    insights,
    jobs,
    onboarding,
    worktrees,
)

HERE = Path(__file__).parent


def sample(root):
    files = {
        "orders/CODEOWNERS": "* @shop/orders\n",
        "shipping/CODEOWNERS": "* @shop/shipping\n",
        "warehouse/CODEOWNERS": "* @shop/warehouse\n",
        "orders/api.py": """@app.post("/v1/orders/cancel")
async def cancel_order(order_id):
    await broker.publish({"order_id": order_id}, topic="order.cancelled")
""",
        "orders/tests/test_cancel.py": """from orders.api import cancel_order

async def test_cancel():
    await cancel_order("123")
""",
        "warehouse/release.py": """@broker.subscriber("order.cancelled")
def release(event):
    requests.post("https://wms.example/release", json=event)
""",
        "shipping/listener.py": """@broker.subscriber("order.cancelled")
def cancel_shipment(event):
    requests.post("https://carrier.example/cancel", json=event)
""",
        "partners/rules.depvoyage.jsonl": (HERE / "sample.jsonl").read_text(),
        "partners/timeout.incident.jsonl": (HERE / "sample.incident.jsonl").read_text(),
    }
    for path, body in files.items():
        dest = root / path
        dest.parent.mkdir(exist_ok=True)
        dest.write_text(body)


def rows(db, sql, params=()):
    cursor = db.execute(sql, params)
    names = [c[0] for c in cursor.description]
    return [dict(zip(names, row)) for row in cursor]


# Python import relationships are joined on demand in the graph engine.
LINKS = """SELECT path,src,rel,dst,line FROM edges
    UNION ALL
    SELECT r.path,r.node,r.role,d.node,r.line FROM bindings r
    JOIN bindings d ON d.symbol=r.symbol
    WHERE (d.role IN ('definition','alias_definition') OR (d.role='package_definition'
                  AND substr(d.path,1,instr(d.path,'/')) != substr(r.path,1,instr(r.path,'/')))) AND r.role IN ('py_calls','py_receiver')"""


def summary(db, path, *, overview=True, trace_details=False):
    status = graph.provider_status(db)
    counts = dict(db.execute(f"SELECT rel,count(*) FROM ({LINKS}) GROUP BY rel")) if overview else {}
    services = rows(
        db,
        """SELECT CASE WHEN instr(path,'/') THEN substr(path,1,instr(path,'/')-1)
        ELSE '.' END AS folder, count(*) files,count(error) errors FROM files GROUP BY folder
        ORDER BY files DESC,folder""",
    )
    detail = (
        """,count(*) OVER() AS total,group_concat(DISTINCT service) AS services,
        sum(coalesce(json_extract(body,'$.error'),0)) AS errors,
        group_concat(DISTINCT json_extract(body,'$.http_status')) AS http"""
        if trace_details
        else ""
    )
    traces = rows(
        db,
        f"""SELECT trace,environment,max(at) AS latest,count(*) records{detail}
        FROM incidents WHERE trace IS NOT NULL GROUP BY trace,environment ORDER BY latest DESC LIMIT 101""",
    )
    return dict(
        status=status,
        readiness=(
            dashboard_browse.coverage(db)
            if overview or status["native"]["files"] <= 5000
            else dict(deferred=True, languages={}, conflicts={}, missing={})
        ),
        counts=counts,
        folders=services,
        traces=traces,
        coverage=graph.COVERAGE,
        mcp=onboarding.server(path),
        suggestions=onboarding.suggestions(db) if overview else [],
    )


class Workspace:
    def __init__(self, home, demo=True, *, progress=None, shared=None, review_state=None):
        self.reader = None
        self.shared = shared
        self.review_state = review_state
        self.progress = progress
        self.home = home.resolve()
        self.home.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.home.stat().st_mode & 0o077 or self.home.stat().st_uid != os.geteuid():
            raise ValueError("Use a private dashboard directory (mode 700)")
        self.catalog = self.home / "repos.json"
        self.repos = json.loads(self.catalog.read_text()) if self.catalog.exists() else {}
        if not demo:
            return
        with TemporaryDirectory() as tmp:
            sample(Path(tmp))
            self.index("demo", Path(tmp))

    def workspace_details(self, key):
        path = self.home / (key + ".sqlite")
        try:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                metadata = dict(
                    db.execute(
                        "SELECT key,value FROM metadata WHERE key IN ('refreshed_at','checkout_stats','checkout_times','full_refresh','worktrees')"
                    )
                )
                return {
                    "index": str(path),
                    "bytes": path.stat().st_size,
                    "worktrees": json.loads(metadata.get("worktrees", "{}")),
                    "indexed": metadata.get("full_refresh", metadata.get("refreshed_at")),
                    "times": json.loads(metadata.get("checkout_times", "{}")),
                    "repositories": json.loads(metadata.get("checkout_stats", "null")),
                }
        except (sqlite3.Error, ValueError):
            return {"unavailable": True}

    def selection(self, key):
        path = self.home / (key + ".sqlite")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
            return folders.saved(db)

    def index(self, key, root, selection=None, job=None):
        if not root.is_dir() or root == root.parent:
            raise ValueError("Choose an existing project directory.")
        path = self.home / (key + ".sqlite")
        if selection is None:
            selection = (self.selection(key) or {}) if path.exists() else {}
        with jobs.writer(path) as db:
            if job:
                db.set_progress_handler(job.interrupted, 10000)
            return engine.index(
                db, root, code=True, progress=self.progress, folder_selection=selection, job=job
            )

    def run(self, action, key="demo", value="", args=None):
        if args is not None and not isinstance(args, dict):
            raise ValueError("Invalid request arguments.")
        try:
            return self._run(action, key, value, args or {})
        except sqlite3.OperationalError as exc:
            if jobs.busy(exc):
                raise jobs.Busy("Workspace index is busy. Retry after the current update.") from exc
            raise

    def add(self, root, selection, parallel=None, *, choices=None, reset=False):
        return self.change(
            "add",
            None,
            str(root),
            {"parallel": parallel, "choices": choices or [], "reset": reset},
            selection,
        )

    def catalog_entries(self):
        return json.loads(self.catalog.read_text()) if self.catalog.exists() else {}

    def publish(self, key, root):
        # Never wait for a workspace lock or parse files while holding this lock.
        with (self.home / "catalog.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            repos = self.catalog_entries()
            if root is None:
                del repos[key]
            else:
                repos[key] = str(root)
            temp = self.catalog.with_suffix(".tmp")
            temp.write_text(json.dumps(repos))
            temp.replace(self.catalog)
            self.repos = repos

    def change(self, action, key, value, args, selection=None):
        adding = action in ("add", "start_add")
        if adding:
            root = Path(value).expanduser()
            if not root.is_absolute():
                raise ValueError("Enter the full path, for example ~/projects/shop.")
            root = onboarding.root_for(root)
            if args.get("repos"):
                raise ValueError("Select repositories only when refreshing an existing workspace.")
        else:
            repos = self.catalog_entries()
            if key not in repos:
                raise ValueError("Select a local workspace.")
            root = Path(repos[key])
        lock = jobs.acquire(self.home, root)
        try:
            repos = self.catalog_entries()
            if adding:
                key = next((k for k, v in repos.items() if v == str(root)), secrets.token_hex(12))
                if args.get("repos_only") is True:
                    if key in repos and not (self.selection(key) or {}).get("repos_only"):
                        raise ValueError(
                            "Workspace already saved. Use init --repos-only to change its scope."
                        )
                    selection = {"repos_only": True}
            elif repos.get(key) != str(root):
                raise ValueError("Workspace removed. Reload the dashboard.")
            if action == "remove":
                self.publish(key, None)
                lock.close()
                return {"key": key}
            job = jobs.Job(self.home, root, key, args)
            background = action in ("start", "start_add")

            def execute():
                with lock:
                    try:
                        self.index(key, root, selection, job)
                        if adding:
                            self.publish(key, root)
                    except (Exception, KeyboardInterrupt) as exc:
                        if isinstance(exc, (jobs.Cancelled, KeyboardInterrupt)) or job.stopped:
                            error = jobs.Cancelled("Refresh cancelled. The previous index is unchanged.")
                        elif isinstance(exc, sqlite3.Error) and jobs.busy(exc):
                            error = jobs.Busy("Workspace index is busy. Retry after the current update.")
                        else:
                            error = exc
                        job.update(str(error), "cancelled" if isinstance(error, jobs.Cancelled) else "failed")
                        if not background:
                            if isinstance(exc, KeyboardInterrupt):
                                raise
                            raise error
                        if not isinstance(error, jobs.Cancelled):
                            logging.exception("Workspace refresh failed")
                    else:
                        job.update("Index updated", "completed")

            if background:
                threading.Thread(target=execute, name="refresh-" + key, daemon=False).start()
            else:
                execute()
            return {"key": key, "id": job.data["id"]}
        except BaseException:
            lock.close()
            raise

    def preview_scope(self, value, args) -> dict:
        root = Path(value).expanduser()
        if not root.is_absolute():
            raise ValueError("Enter the full folder path.")
        root = onboarding.root_for(root)
        saved = next((k for k, v in self.catalog_entries().items() if v == str(root)), None)
        scope = (self.selection(saved) if saved else None) or {}
        if args.get("repos_only"):
            scope = {"repos_only": True}
        only = folders.selected(root, scope)
        skipped = engine.skipped_counts()
        skip = engine.SKIP.union(scope.get("exclude", ()))
        samples = []
        count = 0
        previous = self.workspace_details(saved).get("worktrees", {}) if saved else {}
        trees = worktrees.plan(root, skip, only, previous)
        sources = (
            source
            for name in sorted(worktrees.roots(trees))
            for source in engine.sources(
                root, skipped, skip, only=only, inactive=worktrees.excluded(trees), subtree=root / name
            )
        )
        for source in sources:
            if source.is_symlink() or not source.is_file():
                continue
            count += 1
            if len(samples) < 10:
                samples.append(str(source.relative_to(root)))
        return dict(
            count=count,
            repositories=sorted(trees),
            examples=samples,
            skipped=skipped,
            exclude=sorted(skip),
            only=sorted(only) if only is not None else None,
        )

    def change_review(self, db, key, args) -> dict:
        from depvoyage import change_report

        engine.require_current_index(db)
        manifest = args.get("manifest")
        if key == "shared" and db.execute("SELECT 1 FROM metadata WHERE key='hub_synced_at'").fetchone():
            if not isinstance(manifest, str) or not manifest.strip():
                raise ValueError("Paste the expected repository manifest for Enterprise review.")
        elif manifest is not None:
            raise ValueError("Open a synchronized graph to check repository revisions.")
        root = Path(self.repos[key]) if key in self.repos else None
        if root and args.get("analysis_mode") in ("before", "proposed", "compare"):
            from depvoyage import change_review

            options = argparse.Namespace(
                file=args["paths"],
                mode=args["analysis_mode"],
                repo=None,
                base=None,
                staged=False,
                requirement=None,
                conditions=[],
                remove=None,
            )
            if (
                not options.file
                or not isinstance(options.file, list)
                or not all(isinstance(p, str) for p in options.file)
            ):
                raise ValueError("Select paths in an active checkout.")
            with jobs.acquire(self.home, root):
                try:
                    report = change_review.local(db, root, options)
                except subprocess.SubprocessError as exc:
                    raise ValueError("Cannot read Git revisions.") from exc
            return dict(report=report, markdown=change_review.render(report, True), choices=[])
        report = change_report.build(db, args["paths"], manifest, root=root)
        if not manifest:
            from depvoyage import review_service

            report["test_commands"] = list(review_service.commands(db, report["paths"]))
            report["related_policies"] = review_service.mapped_policies(db, report["paths"])[:50]
        choices = []
        markdown = change_report.markdown(report, provenance=args.get("provenance"), choices=choices)
        return {"report": report, "markdown": markdown, "choices": choices}

    @contextmanager
    def read_snapshot(self, path, action):
        if self.reader and action in ("browse", "summary"):
            with self.reader.snapshot(path) as snapshot:
                yield snapshot
        else:
            with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
                db.execute("BEGIN")
                yield db, {}

    def _run(self, action, key, value, args):
        if key == "shared" and (
            not self.shared
            or action in ("remove", "refresh", "start", "import", "remove_export", "cancel", "job")
        ):
            raise ValueError("Shared graphs are read-only.")
        if action in ("add", "remove", "refresh", "start", "start_add"):
            return self.change(action, key, value, args)
        if action == "job":
            return jobs.status(self.home, key)
        if action == "cancel":
            return jobs.cancel(self.home, key, value)
        if action == "preview_scope":
            return self.preview_scope(value, args)
        if action in ("summary", "import", "compare", "branches", "compare_source", "remove_export"):
            self.repos = self.catalog_entries()
        if key not in ("demo", "shared") and key not in self.repos:
            raise ValueError("Workspace unavailable. Switch workspaces.")
        path = self.shared if key == "shared" else self.home / (key + ".sqlite")
        if action == "governance_status":
            if key != "shared" or not self.review_state:
                raise ValueError("Open a private graph with --review-state.")
            from depvoyage import governance

            return governance.status(self.review_state, path)
        if action in ("compare", "branches", "compare_source"):
            fields = {"branches": ("repository",), "compare_source": ("repository", "ref", "path")}.get(
                action, ("repository", "base", "head")
            )
            if not all(isinstance(args.get(k), str) and args[k] for k in fields):
                raise ValueError("Choose a repository and two local revisions.")
            if key not in self.repos:
                raise ValueError("Select an indexed local Git workspace.")
            root = Path(self.repos[key])
            with jobs.acquire(self.home, root):
                group = self.workspace_details(key).get("worktrees", {}).get(args.get("repository"))
                if not group or not group["active"]:
                    raise ValueError("Choose an active checkout in this workspace.")
                directory = root / group["active"]
                if directory.resolve() != directory or not directory.is_relative_to(root):
                    raise ValueError("Checkout path changed. Reindex the workspace.")
                scope = self.selection(key) or {}
                if group["active"] == "." and "only" in scope:
                    raise ValueError("Comparing the root checkout requires the whole checkout in scope.")
                if worktrees.describe(directory)[0] != group["id"]:
                    raise ValueError("Checkout identity changed. Reindex the workspace.")
                try:
                    if action == "branches":
                        branches = worktrees.git(
                            directory,
                            "for-each-ref",
                            "--sort=-committerdate",
                            "--count=100",
                            "--format=%(refname:strip=2)",
                            "refs/heads",
                        )
                        return {"branches": branches.splitlines()}
                    exclude = scope.get("exclude", ())
                    if action == "compare_source":
                        return worktrees.compare_source(
                            directory, args["ref"], exclude, args["path"], args["line"]
                        )
                    report = worktrees.compare(
                        directory, args["base"], args["head"], exclude, merge_base=args.get("merge") == "on"
                    )
                    report["prefix"] = "" if group["active"] == "." else group["active"] + "/"
                    return report
                except subprocess.SubprocessError as exc:
                    raise ValueError("Could not read the selected Git revisions.") from exc
        if action == "remove_export" and key in self.repos:
            from depvoyage.providers.store import remove_export

            with jobs.acquire(self.home, self.repos[key]), jobs.writer(path) as db:
                return remove_export(db, args["provider"], args["artifact"])
        if action == "import" and key in self.repos:
            from depvoyage.providers import ingest

            artifact = Path(value).expanduser()
            if not artifact.is_absolute() or not artifact.is_file():
                raise ValueError("Provide a full path to a local JSON export.")
            with jobs.acquire(self.home, self.repos[key]), jobs.writer(path) as db:
                return ingest(
                    db,
                    args["provider"],
                    artifact,
                    attest=args.get("attest") is True,
                    preview=args.get("preview") is True,
                    expected=args.get("artifact"),
                    generation=args.get("generation"),
                )
        with self.read_snapshot(path, action) as (db, cache):
            if "_generation" in args:
                args = dict(args)
                evidence.verify(db, args.pop("_generation"))
            if action == "change_review":
                return self.change_review(db, key, args)
            if action == "find_in_files":
                engine.require_current_index(db)
                return dashboard_search.find(db, **args)
            if action == "browse":
                changed = set()
                warning = None
                if isinstance(args.get("filters"), dict) and args["filters"].get("status") == "changed":
                    if key not in self.repos:
                        raise ValueError("Choose a managed Git workspace.")
                    engine.require_current_index(db)
                    repos = dashboard_views.local_changes(db, Path(self.repos[key]), collect=changed)[
                        "repositories"
                    ]
                    if not repos or any(r.get("error") for r in repos):
                        warning = "Git status unavailable for some or all checkouts. Check Local Changes in Team review."
                return dict(
                    dashboard_browse.browse(db, LINKS, changed=changed, cache=cache, **args), warning=warning
                )
            if action == "components":
                section = args.get("section", "architecture")
                if section not in ("architecture", "services", "folders", "files", "guide"):
                    raise ValueError("Choose an architecture level.")
                return insights.architecture(
                    db, section, args.get("query", ""), args.get("offset", 0), 20, expanded=True
                )
            if action == "services":
                return dashboard_views.services(db, **args)
            if action == "local_changes":
                if key not in self.repos:
                    raise ValueError("Select a managed local workspace to see Git changes.")
                engine.require_current_index(db)
                root = Path(self.repos[key])
                data = dashboard_views.local_changes(
                    db, root, args.get("offset", 0), query=args.get("query", "")
                )
                if args.get("check"):
                    changed = [f for repo in data["repositories"] for f in repo["changes"] if f["indexed"]]
                    states = dashboard_views.review_snapshot(db, root, [f["path"] for f in changed])
                    for file, state in zip(changed, states["files"]):
                        file["state"] = state["state"]
                return data
            if action == "freshness":
                return dashboard_views.freshness(db)
            if action == "inventory":
                return dashboard_views.inventory(db, **args)
            if action == "service_map":
                return dashboard_views.service_map(db, **args)
            if action == "file_review":
                result = dashboard_views.file_review(db, **args)
                server = onboarding.server(path)
                result["cli"] = shlex.join(
                    [
                        server["command"],
                        *server["args"][:-1],
                        "impact_summary",
                        "--path=" + result["file"]["path"],
                        "--limit",
                        "10",
                        "--offset",
                        str(args.get("offset", 0)),
                    ]
                )
                return result
            if action == "summary":
                overview = args.get("overview", True) or args.get("details", False)
                if overview or args.get("traces"):
                    base = summary(db, path, overview=overview, trace_details=args.get("traces"))
                else:
                    if "summary" not in cache:
                        cache["summary"] = summary(db, path, overview=False)
                    base = cache["summary"]
                result = dict(
                    base,
                    repos=self.repos,
                    shared=bool(self.shared),
                    governance=key == "shared" and bool(self.review_state),
                    enterprise=key == "shared"
                    and bool(db.execute("SELECT 1 FROM metadata WHERE key='hub_synced_at'").fetchone()),
                )
                if args.get("overview") and key in self.repos:
                    changes = dashboard_views.local_changes(db, Path(self.repos[key]))
                    paths = [
                        f["path"] for repo in changes["repositories"] for f in repo["changes"] if f["indexed"]
                    ]
                    result["attention"] = dict(
                        total=changes["total"],
                        unavailable=any(repo.get("error") for repo in changes["repositories"]),
                        checked=len(paths),
                        summary=graph.run(db, "review_change", paths=paths)["summary"] if paths else None,
                    )
                if args.get("tools"):
                    result["compact"] = sorted(graph.COMPACT)
                if args.get("tools") and key in self.repos:
                    from depvoyage.providers.store import installed

                    if installed(db):
                        result["artifacts"] = rows(
                            db,
                            """SELECT provider,artifact, max(imported) imported, revision,peer_revision,count(*) links
                            FROM provider_links GROUP BY provider,artifact,revision,peer_revision ORDER BY provider,links DESC LIMIT 100""",
                        )
                if args.get("search") and result["status"]["native"]["source_search"]:
                    result["search"] = dashboard_search.options(db)
                if args.get("impact"):
                    result["capabilities"] = [
                        n
                        for (n,) in db.execute(
                            "SELECT DISTINCT node FROM words WHERE node GLOB 'capability:*' OR node GLOB 'alias:*' ORDER BY node LIMIT 200"
                        )
                    ]
                    conditions = set()
                    for (body,) in db.execute(
                        "SELECT body FROM edges JOIN excerpts USING(path,line) WHERE rel IN ('blocks','supports') LIMIT 500"
                    ):
                        try:
                            rule = json.loads(body)
                            if isinstance(rule, dict) and isinstance(rule.get("conditions"), list):
                                conditions.update(c for c in rule["conditions"] if isinstance(c, str))
                        except (ValueError, TypeError):
                            continue
                    result["conditions"] = sorted(conditions)[:100]
                if args.get("compare") and key in self.repos:
                    result["checkouts"] = worktrees.load(db)
                if key not in ("demo", "shared"):
                    result["job"] = jobs.status(self.home, key)
                if args.get("workspaces"):
                    result["workspaces"] = {
                        k: dict(self.workspace_details(k), job=jobs.status(self.home, k))
                        for k in result["repos"]
                    }
                return result
            if action == "api":
                return dashboard_catalog.browse(db, **args)
            if action == "links":
                return rows(
                    db,
                    f"""SELECT src AS source,rel AS relation,dst AS target,path,line,body,files.digest
                    FROM ({LINKS}) LEFT JOIN excerpts USING(path,line) LEFT JOIN files USING(path)
                    WHERE instr(lower(src||' '||rel||' '||dst||' '||path),lower(?))>0
                    ORDER BY rel IN ('flows_to','controls','returns_to'),path,line,src,rel,dst LIMIT 201""",
                    (value,),
                )
            if action not in graph.FUNCTIONS or not isinstance(args, dict):
                raise ValueError("Unknown query.")
            if action == "search_code" and "filters" in args:
                engine.require_current_index(db)
                result = dashboard_search.ranked(db, **args)
            else:
                result = graph.run(db, action, **args)
            if action in ("expand_node", "find_path", "plan_business_change"):
                for row in result["evidence"]:
                    if row.get("provider", "native") == "native":
                        try:
                            row["body"] = graph.get_evidence(db, row["path"], row["line"], row["digest"])[
                                "untrusted_excerpt"
                            ]
                        except ValueError:
                            if key != "shared":
                                raise
                            # Hub bundles normally omit source excerpts.
                            row["body"] = None
            if action == "search_code":
                for hit in result["matches"]:
                    body = db.execute(
                        """SELECT body FROM chunks JOIN code_search ON id=code_search.rowid
                        WHERE path=? AND start=?""",
                        (hit["path"], hit["start"]),
                    ).fetchone()[0]
                    lines = body.split("\n")
                    index = hit["line"] - hit["start"]
                    first = max(0, index - 2)
                    hit["start"] += first
                    hit["body"] = "\n".join(s[:400] for s in lines[first : index + 3])
            return result


class Handler(BaseHTTPRequestHandler):
    timeout = 10

    def reply(self, status, data, mime="application/json"):
        if not isinstance(data, bytes):
            data = json.dumps(data).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def log_request(self, code="-", size="-"):
        # Keep local source queries and the private launch URL out of access logs.
        pass

    def do_GET(self):
        files = {
            "/": ("web.html", "text/html"),
            "/web.tasks.js": ("web.tasks.js", "text/javascript"),
            "/web.review.js": ("web.review.js", "text/javascript"),
            "/web.js": ("web.js", "text/javascript"),
            "/web.css": ("web.css", "text/css"),
        }
        if self.path not in files:
            return self.reply(404, {})
        name, mime = files[self.path]
        self.reply(200, (HERE / name).read_bytes(), mime)

    def do_POST(self):
        host = f"127.0.0.1:{self.server.server_port}"
        if (
            self.path != "/api"
            or self.headers.get("Host") != host
            or self.headers.get("Origin") != "http://" + host
            or self.headers.get("Authorization") != "Bearer " + self.server.token
        ):
            return self.reply(403, {"error": "Open the private link printed in your terminal."})
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 65536:
                raise ValueError("Invalid request size.")
            data = self.server.workspace.run(**json.loads(self.rfile.read(length)))
        except (OSError, ValueError, TypeError, KeyError, sqlite3.Error, RecursionError) as exc:
            return self.reply(400, {"error": str(exc)})
        self.reply(200, data)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=8765)
    onboarding.workspace_options(parser)
    parser.add_argument("--graph", type=Path, help="Open a local hub graph or replica read-only")
    parser.add_argument("--review-state", type=Path, help="Inspect a registered release with --graph")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    key = None
    if args.workspace is not None:
        try:
            key = onboarding.workspace_key(Workspace(args.home, demo=False).repos, args.workspace)
        except (ValueError, OSError) as exc:
            parser.error(str(exc))
    start(args, key)


def start(args, key=None):
    shared = getattr(args, "graph", None)
    review_state = getattr(args, "review_state", None)
    if review_state and not shared:
        raise SystemExit("Use --review-state with --graph.")
    if shared:
        if args.workspace is not None or getattr(args, "root", None):
            raise SystemExit("Choose either --graph or a workspace.")
        shared = shared.resolve(strict=True)
        with closing(sqlite3.connect(shared.as_uri() + "?mode=ro", uri=True)) as db:
            engine.require_current_index(db)
            meta = dict(db.execute("SELECT key,value FROM metadata"))
            if meta.get("mode") != "hub" and "replica" not in meta:
                raise SystemExit("Expected a synchronized hub graph or published replica.")
        key = "shared"
    try:
        server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    except OSError as exc:
        raise SystemExit(f"{exc}. Try --port 0 for a free port.")
    with server, closing(dashboard_browse.Reader()) as reader:
        server.workspace = Workspace(args.home, shared=shared, review_state=review_state)
        server.workspace.reader = reader
        server.token = secrets.token_urlsafe(32)
        url = f"http://127.0.0.1:{server.server_port}/#{server.token}"
        if key:
            url += ":" + key
        print(f"Open this private link on this computer\n{url}\nPress Ctrl+C to stop.", flush=True)
        if not args.no_browser:
            webbrowser.open(url)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
