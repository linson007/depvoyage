"""Prepare managed filesystem deltas outside the workspace write transaction."""

import hashlib
import json
import multiprocessing
import os
from collections import deque
from concurrent.futures import ProcessPoolExecutor
from tempfile import TemporaryFile

from depvoyage import engine, worktrees


def owner(path, checkouts):
    directory = path.rpartition("/")[0]
    while directory and directory not in checkouts:
        directory = directory.rpartition("/")[0]
    return directory or ("." if "." in checkouts else None)


def prepare_file(root, path, previous):
    file = root / path
    if file.resolve() != file or root not in file.parents:
        raise ValueError("A source path changed during indexing. Retry the refresh.")
    try:
        data = file.read_bytes()
    except OSError as exc:
        return "", engine.ParsedFile(None, [], [], [], [], [], [], type(exc).__name__ + ": cannot read file")
    digest = hashlib.sha256(data).hexdigest()
    if digest == previous:
        return None
    return digest, engine.parse_file(path, data)


def families(roles, relations):
    """Invalidate joins on both removal and insertion of their input facts."""
    result = set()
    for role in roles:
        if role.startswith("rpc_"):
            result.add("rpc")
        if role.startswith("kit_") or role == "deploy_host":
            result.add("go")
        if role.startswith("deploy_"):
            result.add("deployment")
        if role in (
            "definition", "reexport", "py_calls", "alias_definition", "package_definition",
            "imports_symbol", "py_receiver", "type_check", "py_argument", "py_result",
        ):
            result.add("python")
        if role == "http_route":
            result.update(("http", "spring"))
        if role.startswith("svc_") or role == "deploy_selector":
            result.update(("http", "topics"))
    for rel in relations:
        if rel.startswith("calls_") or rel in ("handles", "context_path"):
            result.add("http")
        if rel in ("handles", "context_path", "application_name"):
            result.add("spring")
        if rel in ("application_name", "resolves_to", "feign_calls", "webclient_calls"):
            result.add("http")
        if rel in ("publishes", "consumes", "resolves_to", "reads_table", "writes_table", "defines_table"):
            result.add("topics")
    return result


class Stage:
    def __init__(self, job, stack):
        self.job = job
        # Anonymous, private spill file. Never deserialize executable objects from disk.
        self.spool = stack.enter_context(TemporaryFile(mode="w+t", encoding="utf8", dir=job.home))
        self.dirty = set()
        self.changed = 0

    def prepare(self, db, root, skip, only, progress, metadata, version):
        job = self.job
        job.update("Scanning")
        previous = json.loads(metadata.get("checkout_stats", "{}"))
        saved = {} if job.reset else worktrees.load(db)
        if job.targets:
            if previous and not saved:
                raise ValueError("Run a full refresh once to group existing worktrees.")
            self.trees = saved
            job.targets = {saved[name]["active"] if name in saved else name for name in job.targets}
            for name, group in saved.items():
                active = group["active"]
                if active in job.targets:
                    base = root / active
                    if base.resolve() != base or not (base / ".git").exists():
                        raise ValueError(
                            f"Saved worktree {active!r} is missing. Select another worktree for {name!r}."
                        )
                    identity, info = worktrees.describe(base)
                    if identity != group["id"]:
                        raise ValueError("Checkout identity changed. Run a full workspace refresh.")
                    group["members"][active] = info
        else:
            self.trees = worktrees.plan(
                root, skip, only, saved, choices=job.choices, switch=job.switch, check=job.check
            )
        self.inactive = worktrees.excluded(self.trees)
        targets = job.targets
        compatible = metadata.get("extractors") == version
        if targets and (not compatible or not targets.issubset(previous)):
            raise ValueError(
                "Select indexed Git repositories. Run a full refresh after parser or checkout changes."
            )
        self.checkouts = previous.copy() if targets else {}
        self.full_refresh = metadata.get("full_refresh", metadata.get("refreshed_at"))
        self.times = json.loads(metadata.get("checkout_times", "{}")) if targets else {}
        if targets:
            for name in previous:
                self.times.setdefault(name, metadata.get("refreshed_at"))
        self.skipped = engine.skipped_counts()
        self.old = {}
        if compatible and targets and "." not in targets:
            # Use the path index. The character after "/" is "0" under
            # SQLite's binary collation, including for names containing % or _.
            for name in targets:
                for path, digest in db.execute(
                    "SELECT path,digest FROM files WHERE path>=? AND path<?", (name + "/", name + "0")
                ):
                    if owner(path, previous) in targets:
                        self.old[path] = digest
        elif compatible:
            for path, digest in db.execute("SELECT path,digest FROM files"):
                if not targets or owner(path, previous) in targets:
                    self.old[path] = digest

        groups = {}

        def register(directory):
            name = str(directory)
            if targets and name not in targets:
                raise ValueError("Git checkout layout changed. Run a full workspace refresh.")
            self.checkouts[name] = {"files": 0, "errors": 0}
            groups[name] = deque()

        # Only descend through selected checkout trees. A nested checkout owns
        # its files independently, even when its parent is also selected.
        def visit(directory, dirs, checkout):
            job.check()
            relative = directory.relative_to(root)
            if targets:
                if str(relative) in previous and not checkout:
                    raise ValueError("Git checkout missing. Run a full workspace refresh.")
                dirs[:] = [d for d in dirs if str(relative / d) not in previous]
            if checkout:
                register(relative)

        for name in sorted(targets or worktrees.roots(self.trees)):
            base = root / name
            if targets and (base.resolve() != base or not (base / ".git").exists()):
                raise ValueError("Git checkout missing or moved. Run a full workspace refresh.")
            for file in engine.sources(
                root, self.skipped, skip, only=only, visit=visit, subtree=base, inactive=self.inactive
            ):
                if file.is_symlink() or not file.is_file():
                    continue
                path = str(file.relative_to(root))
                repo = owner(path, self.checkouts)
                if repo is not None:
                    self.checkouts[repo]["files"] += 1
                if repo not in groups:
                    groups[repo] = deque()
                groups[repo].append(path)
        if set(self.checkouts) != {group["active"] for group in self.trees.values()}:
            raise ValueError("Checkout layout changed during discovery. Retry a full workspace refresh.")
        job.counts = {k: [0, len(v)] for k, v in groups.items() if k is not None}
        job.total = sum(map(len, groups.values()))
        job.update("Parsing")
        if progress:
            progress.begin_batch(job.counts)
        self.parse(root, groups, progress)
        if progress:
            progress.finish()
        job.update("Waiting for writer")

    def parse(self, root, groups, progress):
        job = self.job
        queues = deque((repo, paths) for repo, paths in groups.items() if paths)
        pending = deque()
        workers = min(job.parallel or (min(4, os.cpu_count() or 1) if job.total >= 128 else 1), job.total)
        pool = None
        if workers > 1:
            pool = ProcessPoolExecutor(workers, mp_context=multiprocessing.get_context("spawn"))
        try:
            # Round robin prevents a large checkout from monopolizing the worker pool.
            while queues or pending:
                job.check()
                if queues and len(pending) < workers * 2:
                    repo, paths = queues.popleft()
                    path = paths.popleft()
                    if paths:
                        queues.append((repo, paths))
                    args = root, path, self.old.pop(path, None)
                    if pool:
                        pending.append((repo, path, pool.submit(prepare_file, *args)))
                        continue
                    result = prepare_file(*args)
                else:
                    repo, path, future = pending.popleft()
                    result = future.result()
                if result is not None:
                    self.spool.write(json.dumps((path, *result)) + "\n")
                    self.changed += 1
                if repo is not None:
                    job.counts[repo][0] += 1
                    if progress:
                        progress.processed(repo, *job.counts[repo])
                job.advance()
        finally:
            if pool:
                pool.shutdown(cancel_futures=True)

    def invalidate(self, db, path):
        roles = (r for (r,) in db.execute("SELECT role FROM bindings WHERE path=?", (path,)))
        relations = (r for (r,) in db.execute("SELECT rel FROM edges WHERE path=?", (path,)))
        self.dirty.update(families(roles, relations))

    def timestamps(self, stamp):
        for name in self.job.targets or self.checkouts:
            self.times[name] = stamp
        return json.dumps(self.times)

    def apply(self, db):
        job = self.job
        job.total = self.changed + len(self.old)
        job.done = 0
        job.update("Applying changes")
        for path in self.old:
            self.invalidate(db, path)
            engine.clear(db, path)
            job.advance()
        self.spool.seek(0)
        for line in self.spool:
            path, digest, fields = json.loads(line)
            parsed = engine.ParsedFile(*fields)
            self.invalidate(db, path)
            engine.store_parsed(db, path, digest, parsed)
            self.dirty.update(families((p[1] for p in parsed.ports), (e[1] for e in parsed.edges)))
            job.advance()
        for row in self.checkouts.values():
            row["errors"] = 0
        for (path,) in db.execute("SELECT path FROM files WHERE error IS NOT NULL"):
            repo = owner(path, self.checkouts)
            if repo is not None:
                self.checkouts[repo]["errors"] += 1

        def save(key, value):
            db.execute(
                "INSERT OR REPLACE INTO metadata VALUES(?,?)", (key, json.dumps(value, sort_keys=True))
            )

        save("worktrees", self.trees)
        save("checkout_stats", self.checkouts)
        if not job.targets:
            save("skipped", self.skipped)
        return self.changed, len(self.old)
