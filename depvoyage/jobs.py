"""Local managed refresh coordination shared by CLI and dashboard processes."""

import fcntl
import hashlib
import json
import os
import re
import secrets
import sqlite3
import stat
from contextlib import closing, contextmanager
from time import monotonic, sleep


class Busy(ValueError):
    pass


class Cancelled(ValueError):
    pass


def acquire(home, root):
    name = hashlib.sha256(os.fsencode(root)).hexdigest()
    lock = (home / (name + ".lock")).open("a")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        lock.close()
        raise Busy("This workspace is already being updated. Check progress under Workspaces.") from None
    return lock


def busy(exc):
    return getattr(exc, "sqlite_errorcode", 0) & 255 in (5, 6) or "locked" in str(exc).lower()


@contextmanager
def writer(path):
    # Managed indexes live in the private, local dashboard directory. Immutable
    # replicas, --db snapshots and publication paths retain their own policies.
    # Use the gateway's private file mode even under a permissive umask.
    # Repair older managed files before SQLite creates its WAL sidecars.
    fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_nlink != 1:
            raise PermissionError("Use a private, service-owned workspace database.")
        if info.st_mode & 0o077:
            os.fchmod(fd, 0o600)
    finally:
        os.close(fd)
    with closing(sqlite3.connect(path, timeout=5)) as db:
        for attempt in range(3):
            try:
                mode = db.execute("PRAGMA journal_mode=WAL").fetchone()[0]
                if mode != "wal":
                    raise ValueError("Use a local dashboard directory with SQLite WAL support.")
                break
            except sqlite3.OperationalError as exc:
                if not busy(exc) or attempt == 2:
                    raise
                sleep(0.1 * (attempt + 1))
        yield db


def status(home, key):
    if not isinstance(key, str) or not re.fullmatch("[a-f0-9]{24}", key):
        raise ValueError("Unknown workspace job.")
    path = home / (key + ".job")
    try:
        result = json.loads(path.read_text())
    except FileNotFoundError:
        return {}
    if result["state"] == "running":
        try:
            with acquire(home, result["root"]):
                result = json.loads(path.read_text())
                if result["state"] == "running":
                    result.update(state="failed", phase="Refresh interrupted. Retry the refresh.")
        except Busy:
            result["cancelling"] = (home / (result["id"] + ".cancel")).exists()
    return result


def cancel(home, key, token):
    current = status(home, key)
    if current.get("state") != "running" or current["id"] != token or current["phase"] == "Committing":
        raise ValueError("This job is no longer running.")
    (home / (token + ".cancel")).touch()
    return {"requested": True}


class Job:
    def __init__(self, home, root, key, args):
        targets = args.get("repos", [])
        if not isinstance(targets, list) or any(not isinstance(t, str) or not t for t in targets):
            raise ValueError("Expected a list of indexed repository names.")
        self.targets = set(targets)
        self.choices = args.get("choices", [])
        self.switch = args.get("switch")
        if not isinstance(self.choices, list) or any(not isinstance(v, str) for v in self.choices):
            raise ValueError("Invalid worktree selection.")
        if self.switch is not None and (
            not isinstance(self.switch, list)
            or len(self.switch) != 2
            or not all(isinstance(v, str) for v in self.switch)
        ):
            raise ValueError("Expected a repository and worktree path.")
        if self.targets and (self.switch or self.choices):
            raise ValueError("Switching worktrees requires a full refresh.")
        self.reset = args.get("reset", False)
        self.parallel = args.get("parallel")
        if self.parallel is not None and (type(self.parallel) is not int or not 1 <= self.parallel <= 16):
            raise ValueError("Choose between 1 and 16 parsing workers.")
        self.home = home
        self.path = home / (key + ".job")
        token = secrets.token_hex(16)
        self.signal = home / (token + ".cancel")
        self.data = {
            "id": token,
            "key": key,
            "root": str(root),
            "state": "running",
            "targets": sorted(self.targets),
        }
        self.counts = {}
        self.done = self.total = 0
        self.last = self.checked = 0
        self.stopped = False
        self.update("Preparing")

    def interrupted(self):
        now = monotonic()
        if now - self.checked > 0.1:
            self.checked = now
            self.stopped = self.signal.exists()
        return self.stopped

    def check(self):
        if self.interrupted():
            raise Cancelled("Refresh cancelled. The previous index is unchanged.")

    def advance(self):
        self.done += 1
        self.check()
        if monotonic() - self.last > 0.3:
            self.update(self.data["phase"])

    def update(self, phase, state="running"):
        if state == "running":
            self.checked = 0
            self.check()
        self.last = monotonic()
        self.data.update(phase=phase, state=state, done=self.done, total=self.total, counts=self.counts)
        temp = self.path.with_suffix(".job.tmp")
        temp.write_text(json.dumps(self.data))
        temp.replace(self.path)
        if state != "running":
            self.signal.unlink(missing_ok=True)
