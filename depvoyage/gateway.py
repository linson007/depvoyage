"""Local multi-user MCP relay. One Unix connection and policy decision per message."""

import argparse
import ctypes
import errno
import json
import os
import random
import socket
import socketserver
import sqlite3
import stat
import struct
import sys
import threading
import time
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from depvoyage import engine, graph, metrics
from depvoyage.json_util import unique

MAX_REQUEST = 65536
AUDIT_BYTES = 64 * 1024 * 1024
AUDIT_LOCK = threading.Lock()
SYNC_LOCK = threading.Lock()
_written: dict = {}
_synced: dict = {}


def peer_uid(conn):
    if sys.platform == "linux":
        fmt = "iII"
        credentials = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize(fmt))
        return struct.unpack(fmt, credentials)[1]
    if sys.platform == "darwin":
        uid, gid = ctypes.c_uint(), ctypes.c_uint()
        getpeereid = ctypes.CDLL(None, use_errno=True).getpeereid
        getpeereid.argtypes = [ctypes.c_int, ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint)]
        if getpeereid(conn.fileno(), ctypes.byref(uid), ctypes.byref(gid)):
            raise OSError(ctypes.get_errno(), "Peer identity unavailable")
        return uid.value
    raise OSError("Unsupported platform")


def check_file(info, private=False):
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_uid != os.geteuid()
        or info.st_mode & (0o077 if private else 0o022)
    ):
        raise PermissionError("Check ownership and mode of gateway files")


def grants(path, uid):
    with path.open() as handle:
        check_file(os.fstat(handle.fileno()))
        policy = json.load(handle, object_pairs_hook=unique)
    if not isinstance(policy, dict) or set(policy) != {"users"} or not isinstance(policy["users"], dict):
        raise ValueError("Expected users mapping")
    return permission(policy["users"].get(str(uid)))


def permission(grant):
    tools = set(graph.FUNCTIONS)
    if isinstance(grant, dict):
        if (
            set(grant) != {"folders", "tools"}
            or not isinstance(grant["tools"], list)
            or any(not isinstance(name, str) or name not in tools for name in grant["tools"])
        ):
            raise PermissionError("Invalid tool list")
        tools = set(grant["tools"])
        grant = grant["folders"]
    return validated(grant), tools


def validated(folders):
    if (
        not isinstance(folders, list)
        or not folders
        or any(
            not isinstance(folder, str)
            or not folder.strip()
            or any(part in ("", ".", "..", "*") for part in folder.split("/"))
            for folder in folders
        )
    ):
        raise PermissionError("No valid grants")
    return folders


def narrow(allowed, subject):
    """Intersect folder trees. The deeper grant wins when one contains the other."""
    return sorted(
        {
            a if a == b or a.startswith(b + "/") else b
            for a in allowed
            for b in subject
            if a == b or a.startswith(b + "/") or b.startswith(a + "/")
        }
    )


def failure(request, message):
    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32001, "message": message}}


def flush(path):
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def audit(path, uid, request, outcome, elapsed, principal=None):
    params = request.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    event = {
        "at": datetime.now(timezone.utc).isoformat(),
        "uid": uid,
        **(principal or {}),
        "duration_ms": round(elapsed * 1000, 3),
        "method": request["method"]
        if request.get("method")
        in ("initialize", "notifications/initialized", "tools/list", "tools/call", "ping")
        else "other",
        "tool": tool if tool in [t["name"] for t in graph.TOOLS] else None,
        "outcome": outcome,
    }
    data = (json.dumps(event) + "\n").encode()
    key = str(path)
    with AUDIT_LOCK:
        if path.exists():
            info = path.lstat()
            check_file(info, private=True)
            if info.st_size + len(data) > AUDIT_BYTES:
                # Keep completed segments for the operator's retention policy.
                flush(path)
                _synced[key] = _written.get(key, 0)
                path.rename(path.with_name(f"{path.name}.{time.time_ns()}"))
        fd = os.open(path, os.O_APPEND | os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "ab", buffering=0) as handle:
            check_file(os.fstat(fd), private=True)
            if handle.write(data) != len(data):
                raise OSError("Incomplete audit entry")
        _written[key] = ticket = _written.get(key, 0) + 1
    # Every caller waits for its own record. One disk flush can cover several callers.
    with SYNC_LOCK:
        if _synced.get(key, 0) < ticket:
            with AUDIT_LOCK:
                covered = _written[key]
                fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            _synced[key] = max(covered, _synced.get(key, 0))


def authorized(
    db_path,
    policy,
    log,
    uid,
    request,
    federation=None,
    token=None,
    *,
    resource=None,
    issuer=None,
    environment=None,
):
    started = time.monotonic()
    principal = {"environment": environment} if environment else {}
    try:
        if policy is None:
            # The operator chose token grants alone. A token is then mandatory.
            if federation is None:
                raise PermissionError("Token grants require an issuer policy")
            allowed, tools = None, set(graph.FUNCTIONS)
        else:
            allowed, tools = grants(policy, uid)
        if federation is not None:
            from depvoyage import identity

            subject, subject_tools = permission(
                identity.verify(
                    federation,
                    token,
                    check_file,
                    unique,
                    resource=resource,
                    issuer=issuer,
                    principal=principal,
                )
            )
            tools.intersection_update(subject_tools)
            allowed = validated(subject if allowed is None else narrow(allowed, subject))
        elif token is not None or resource is not None:
            raise PermissionError("Federation is disabled")
        if request.get("method") == "tools/call" and request.get("params", {}).get("name") not in tools:
            raise PermissionError("Tool unavailable")
    except Exception:
        outcome = "denied"
        response = failure(request, "Access denied")
    else:
        try:
            check_file(db_path.stat(), private=True)
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
                db.set_progress_handler(lambda: time.monotonic() - started > 20, 10000)
                engine.require_current_index(db)
                graph.restrict(db, allowed)
                response = engine.dispatch(db, request)
                if request.get("method") == "tools/list" and response and "result" in response:
                    response["result"]["tools"] = [t for t in graph.TOOLS if t["name"] in tools]
            outcome = (
                "error"
                if response and ("error" in response or response.get("result", {}).get("isError"))
                else "ok"
            )
        except Exception:
            response = failure(request, "Index unavailable")
            outcome = "error"
    params = request.get("params")
    name = params.get("name") if isinstance(params, dict) else None
    known = isinstance(name, str) and name in graph.FUNCTIONS
    metrics.record(name if known else None, outcome, time.monotonic() - started)
    if request.get("method") == "tools/call" or outcome != "ok":
        try:
            audit(log, uid, request, outcome, time.monotonic() - started, principal)
        except OSError:
            return failure(request, "Audit unavailable")
    return response


class Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def read_line(self, started):
        # A socket timeout alone can be extended indefinitely by partial writes.
        data = self.pending
        while len(data) <= MAX_REQUEST and b"\n" not in data:
            remaining = self.timeout - (time.monotonic() - started)
            if remaining <= 0:
                raise TimeoutError
            self.request.settimeout(remaining)
            part = self.rfile.read1(min(8192, MAX_REQUEST + 1 - len(data)))
            data.extend(part)
            if not part:
                break
        line, sep, self.pending = data.partition(b"\n")
        return bytes(line + sep)

    def handle(self):
        started = time.monotonic()
        self.pending = bytearray()
        uid = None
        token = None
        try:
            reason = "peer_identity"
            uid = peer_uid(self.request)
            reason = "invalid_frame"
            raw = self.read_line(started)
            if raw.startswith(b"Bearer "):
                reason = "invalid_bearer"
                if len(raw) > 16392 or not raw.endswith(b"\n"):
                    raise ValueError
                token = raw[7:-1].decode("ascii")
                raw = self.read_line(started)
            reason = "invalid_frame"
            if len(raw) > MAX_REQUEST or not raw.endswith(b"\n"):
                raise ValueError
            reason = "invalid_json"
            request = json.loads(raw, object_pairs_hook=unique)
            if not isinstance(request, dict):
                raise TypeError
        except (ValueError, TypeError, RecursionError, OSError) as exc:
            audit(
                self.server.paths[2],
                uid,
                {},
                "rejected",
                time.monotonic() - started,
                {"transport": "unix", "reason": "timeout" if isinstance(exc, TimeoutError) else reason},
            )
            response = failure({}, "Invalid request")
        else:
            try:
                with self.server.workers:
                    response = authorized(*self.server.paths, uid, request, self.server.federation, token)
            except OSError:
                response = failure(request, "Peer identity unavailable")
            if "id" not in request:
                return
        if response:
            self.wfile.write(json.dumps(response).encode() + b"\n")


class Gateway(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 1024

    def __init__(self, address, db, policy, log, federation=None, *, workers=16):
        self.federation = federation
        if federation is not None:
            check_file(federation.stat())
        self.paths = (db.resolve(), policy, log)
        if not 1 <= workers <= 128:
            raise ValueError("Expected 1 to 128 workers")
        # Bound pending reads separately so idle peers do not occupy query slots.
        self.workers = threading.BoundedSemaphore(workers)
        self.slots = threading.BoundedSemaphore(workers + 64)
        if len({p.resolve() for p in self.paths}) != 3:
            raise ValueError("Use distinct gateway files")
        check_file(db.stat(), private=True)
        check_file(policy.stat())
        directory = address.parent.stat()
        if directory.st_uid != os.geteuid() or directory.st_mode & 0o022:
            raise PermissionError("Use a service-owned socket directory without group or public writes")
        super().__init__(str(address), Handler)
        os.chmod(address, 0o660)

    def process_request(self, request, client_address):
        self.slots.acquire()
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def connect(address, timeout=30):
    """Retry only pre-send admission failures when the kernel backlog fills."""
    deadline = time.monotonic() + timeout
    delay = 0.005
    while True:
        conn = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        try:
            conn.settimeout(max(0.001, deadline - time.monotonic()))
            conn.connect(str(address))
            return conn
        except OSError as exc:
            conn.close()
            remaining = deadline - time.monotonic()
            if exc.errno not in (errno.EAGAIN, errno.ECONNREFUSED, errno.ENOBUFS) or remaining <= 0:
                raise
            time.sleep(min(remaining, random.uniform(delay / 2, delay)))
            delay = min(0.25, delay * 2)


def relay(address, token_file=None, service_uid=None):
    for line in sys.stdin.buffer:
        with connect(address) as conn:
            if token_file is not None:
                if peer_uid(conn) != service_uid:
                    raise PermissionError("Unexpected gateway account")
                with token_file.open("rb") as handle:
                    check_file(os.fstat(handle.fileno()), private=True)
                    token = handle.read(16386).strip()
                if not token or len(token) > 16384 or any(c < 33 or c > 126 for c in token):
                    raise ValueError("Invalid token file")
                conn.sendall(b"Bearer " + token + b"\n")
            conn.sendall(line.rstrip(b"\n") + b"\n")
            with conn.makefile("rb") as reader:
                response = reader.readline()
            if response:
                sys.stdout.buffer.write(response)
                sys.stdout.buffer.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    serve = commands.add_parser("serve")
    serve.add_argument("--workers", type=int, default=16)
    serve.add_argument("--socket", type=Path, required=True)
    serve.add_argument("--db", type=Path, required=True)
    serve.add_argument("--policy", type=Path, required=True)
    serve.add_argument("--audit", type=Path, required=True)
    serve.add_argument("--issuer-policy", type=Path, help="Require access tokens from this issuer policy")
    serve.add_argument("--metrics-port", type=int, help="Expose Prometheus metrics on this loopback port")
    client = commands.add_parser("relay")
    client.add_argument("--socket", type=Path, required=True)
    client.add_argument("--token-file", type=Path)
    client.add_argument("--service-uid", type=int)
    args = parser.parse_args()
    if args.command == "relay":
        if (args.token_file is None) != (args.service_uid is None):
            parser.error("Pair --token-file with --service-uid")
        relay(args.socket, args.token_file, args.service_uid)
        return
    os.umask(0o077)
    if args.issuer_policy:
        try:
            from depvoyage import identity  # noqa: F401
        except ImportError:
            parser.error("Install requirements/identity.txt first")
    if args.metrics_port:
        metrics.serve(args.db.resolve(), args.metrics_port)
    with Gateway(
        args.socket, args.db, args.policy, args.audit, args.issuer_policy, workers=args.workers
    ) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            args.socket.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
