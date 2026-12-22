"""Local multi-user MCP relay. One Unix connection and policy decision per message."""

import argparse
import ctypes
import json
import os
import socket
import socketserver
import sqlite3
import stat
import struct
import sys
import threading
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

import engine
import graph

MAX_REQUEST = 65536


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


def unique(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("Duplicate policy key")
    return obj


def grants(path, uid):
    with path.open() as handle:
        check_file(os.fstat(handle.fileno()))
        policy = json.load(handle, object_pairs_hook=unique)
    if not isinstance(policy, dict) or set(policy) != {"users"} or not isinstance(policy["users"], dict):
        raise ValueError("Expected users mapping")
    return validated(policy["users"].get(str(uid)))


def validated(folders):
    if (
        not isinstance(folders, list)
        or not folders
        or any(
            not isinstance(folder, str) or not folder.strip() or folder in (".", "..", "*") or "/" in folder
            for folder in folders
        )
    ):
        raise PermissionError("No valid grants")
    return folders


def failure(request, message):
    return {"jsonrpc": "2.0", "id": request.get("id"), "error": {"code": -32001, "message": message}}


def audit(path, uid, request, outcome):
    params = request.get("params")
    tool = params.get("name") if isinstance(params, dict) else None
    event = {
        "at": datetime.now(timezone.utc).isoformat(),
        "uid": uid,
        "method": request["method"]
        if request.get("method")
        in ("initialize", "notifications/initialized", "tools/list", "tools/call", "ping")
        else "other",
        "tool": tool if tool in [t["name"] for t in graph.TOOLS] else None,
        "outcome": outcome,
    }
    fd = os.open(path, os.O_APPEND | os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    with os.fdopen(fd, "ab", buffering=0) as handle:
        check_file(os.fstat(fd), private=True)
        data = (json.dumps(event) + "\n").encode()
        if handle.write(data) != len(data):
            raise OSError("Incomplete audit entry")


def authorized(db_path, policy, log, uid, request, federation=None, token=None):
    try:
        allowed = grants(policy, uid)
        if federation is not None:
            import identity

            subject = validated(identity.verify(federation, token, check_file, unique))
            allowed = validated(sorted(set(allowed).intersection(subject)))
        elif token is not None:
            raise PermissionError("Federation is disabled")
    except (OSError, ValueError, RecursionError, ImportError):
        outcome = "denied"
        response = failure(request, "Access denied")
    else:
        try:
            check_file(db_path.stat(), private=True)
            with closing(sqlite3.connect(db_path.as_uri() + "?mode=ro", uri=True)) as db:
                graph.restrict(db, allowed)
                response = engine.dispatch(db, request)
            outcome = (
                "error"
                if response and ("error" in response or response.get("result", {}).get("isError"))
                else "ok"
            )
        except (OSError, sqlite3.Error, ValueError, RecursionError):
            response = failure(request, "Index unavailable")
            outcome = "error"
    if request.get("method") == "tools/call" or outcome != "ok":
        try:
            audit(log, uid, request, outcome)
        except OSError:
            return failure(request, "Audit unavailable")
    return response


class Handler(socketserver.StreamRequestHandler):
    timeout = 5

    def handle(self):
        raw = self.rfile.readline(MAX_REQUEST + 1)
        token = None
        try:
            if raw.startswith(b"Bearer "):
                if len(raw) > 16392 or not raw.endswith(b"\n"):
                    raise ValueError
                token = raw[7:-1].decode("ascii")
                raw = self.rfile.readline(MAX_REQUEST + 1)
            if len(raw) > MAX_REQUEST or not raw.endswith(b"\n"):
                raise ValueError
            request = json.loads(raw)
            if not isinstance(request, dict):
                raise TypeError
        except (ValueError, TypeError, RecursionError):
            response = failure({}, "Invalid request")
        else:
            try:
                uid = peer_uid(self.request)
                response = authorized(*self.server.paths, uid, request, self.server.federation, token)
            except OSError:
                response = failure(request, "Peer identity unavailable")
            if "id" not in request:
                return
        if response:
            self.wfile.write(json.dumps(response).encode() + b"\n")


class Gateway(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True
    request_queue_size = 32

    def __init__(self, address, db, policy, log, federation=None):
        self.federation = federation
        if federation is not None:
            check_file(federation.stat())
        self.paths = (db.resolve(), policy, log)
        self.slots = threading.BoundedSemaphore(16)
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


def relay(address, token_file=None, service_uid=None):
    for line in sys.stdin.buffer:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(30)
            conn.connect(str(address))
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
    serve.add_argument("--socket", type=Path, required=True)
    serve.add_argument("--db", type=Path, required=True)
    serve.add_argument("--policy", type=Path, required=True)
    serve.add_argument("--audit", type=Path, required=True)
    serve.add_argument("--issuer-policy", type=Path, help="Require access tokens from this issuer policy")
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
            import identity  # noqa: F401
        except ImportError:
            parser.error("Install requirements-identity.txt first")
    with Gateway(args.socket, args.db, args.policy, args.audit, args.issuer_policy) as server:
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
        finally:
            args.socket.unlink(missing_ok=True)


if __name__ == "__main__":
    main()
