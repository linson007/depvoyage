"""Create independent SQLite views using filesystem block sharing when supported."""

import ctypes
import os
import sqlite3
import subprocess
import sys
from contextlib import closing


def clone(source, target):
    """Both paths belong to the operator. Target must be new and in a private directory."""
    if sys.platform == "darwin":
        clonefile = ctypes.CDLL(None, use_errno=True).clonefile
        clonefile.argtypes = (ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint32)
        clonefile.restype = ctypes.c_int
        if clonefile(os.fsencode(source), os.fsencode(target), 0):
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        return "clonefile"
    if sys.platform.startswith("linux"):
        # Closing another descriptor in this process can release SQLite's POSIX locks.
        subprocess.run(["cp", "--reflink=always", "--", source, target], check=True, stderr=subprocess.PIPE)
        return "reflink"
    raise OSError("Filesystem cloning unavailable")


def seed(base, target, require_clone=False):
    """Pin a rollback-journal read transaction until cloning completes.

    A WAL can hold newer committed pages outside the main file. Never clone just
    the main file in that case. The backup API reads the full SQLite snapshot.
    """
    if os.path.lexists(target):
        raise FileExistsError(target)
    base = base.resolve(strict=True)
    original = base.stat()
    with closing(sqlite3.connect(base.as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
        journal = db.execute("PRAGMA journal_mode").fetchone()[0]
        if journal in ("delete", "truncate", "persist"):
            try:
                strategy = clone(base, target)
            except (OSError, AttributeError, subprocess.CalledProcessError) as exc:
                target.unlink(missing_ok=True)
                if require_clone:
                    raise ValueError("A same-volume copy-on-write clone is required") from exc
            else:
                if not os.path.samestat(original, base.stat()):
                    raise ValueError("Base replaced during snapshot")
                target.chmod(0o600)
                return strategy
        if require_clone:
            raise ValueError("Clone requires a rollback-journal base. Use a separate non-WAL snapshot.")
        target.touch(mode=0o600, exist_ok=False)
        with closing(sqlite3.connect(target)) as output:
            db.backup(output)
            output.execute("PRAGMA journal_mode=DELETE")
        return "backup"
