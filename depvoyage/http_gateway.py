"""Stateless Streamable HTTP MCP resource server behind a TLS reverse proxy."""

import argparse
import asyncio
import json
import os
import re
import time
from importlib import import_module
from pathlib import Path
from urllib.parse import urlsplit

from depvoyage import gateway, metrics

VERSION = "2025-06-18"
DISCOVERY = "/.well-known/oauth-protected-resource"


async def respond(send, status, payload=None, headers=()):
    data = json.dumps(payload, allow_nan=False).encode() if payload is not None else b""
    fields = [(b"cache-control", b"no-store"), (b"content-length", str(len(data)).encode()), *headers]
    if data:
        fields.append((b"content-type", b"application/json"))
    await send({"type": "http.response.start", "status": status, "headers": fields})
    await send({"type": "http.response.body", "body": data})


async def request_body(receive):
    data = bytearray()
    while True:
        message = await receive()
        if message["type"] != "http.request":
            raise ValueError("Disconnected")
        data.extend(message.get("body", b""))
        if len(data) > gateway.MAX_REQUEST:
            raise OverflowError
        if not message.get("more_body"):
            break
    obj = json.loads(data.decode(), object_pairs_hook=gateway.unique)
    if not isinstance(obj, dict) or obj.get("jsonrpc") != "2.0" or not isinstance(obj.get("method"), str):
        raise ValueError("Expected a JSON-RPC call or notification")
    if "id" in obj and type(obj["id"]) not in (str, int):
        raise ValueError("Invalid identifier")
    return obj


class Application:
    """The service UID grant is a ceiling. Each token narrows it per request."""

    def __init__(
        self, db, policy, audit, federation, origin, issuer, environments=None, *, review_state=None
    ):
        if not re.fullmatch(r"https://[a-zA-Z0-9.-]+(?::[0-9]+)?", origin):
            raise ValueError("Use an HTTPS origin with no trailing slash")
        if urlsplit(issuer).scheme != "https" or not urlsplit(issuer).hostname:
            raise ValueError("Expected HTTPS issuer")
        self.review_state = review_state
        self.host = urlsplit(origin).netloc.lower()
        self.origin = origin
        self.resource = origin + "/mcp"
        self.issuer = issuer
        self.paths = (db.resolve(), policy, audit)
        self.federation = federation
        # Each environment has its own graph under /mcp/NAME. Access rules stay the same.
        self.environments = {name: path.resolve() for name, path in (environments or {}).items()}
        self.challenge = ('Bearer resource_metadata="' + origin + DISCOVERY + '/mcp"').encode()

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            raise ValueError("HTTP only")

        started = time.monotonic()

        async def reject(status, headers=(), reason=None):
            try:
                await asyncio.to_thread(
                    gateway.audit,
                    self.paths[2],
                    None,
                    {},
                    "rejected",
                    time.monotonic() - started,
                    {
                        "transport": "http",
                        "status": status,
                        "reason": reason
                        or {
                            403: "origin_or_host",
                            404: "route",
                            405: "method",
                            406: "accept",
                            413: "size",
                            415: "content_type",
                        }.get(status, "invalid_body"),
                    },
                )
            except OSError:
                return await respond(send, 503)
            return await respond(send, status, headers=headers)

        headers = {}
        for key, value in scope["headers"]:
            name = key.decode("latin1").lower()
            if name in headers and name in (
                "authorization",
                "host",
                "origin",
                "mcp-protocol-version",
                "content-type",
            ):
                return await reject(400, reason="duplicate_header")
            headers[name] = value.decode("latin1")
        if headers.get("host", "").lower() != self.host or headers.get("origin", self.origin) != self.origin:
            return await reject(403)
        path = scope["path"]
        method = scope["method"]
        environment = path[5:] if path.startswith("/mcp/") else None
        if scope.get("query_string"):
            return await reject(400, reason="query_string")
        if path in (DISCOVERY, DISCOVERY + "/mcp") and method == "GET":
            return await respond(
                send,
                200,
                {
                    "resource": self.resource,
                    "authorization_servers": [self.issuer],
                    "scopes_supported": ["depvoyage:read"],
                    "bearer_methods_supported": ["header"],
                },
            )
        if self.review_state and path.startswith("/review"):
            from depvoyage import portal

            if method == "GET" and path in portal.ASSETS:
                return await portal.asset(send, path)
            if path != "/review/api" or method != "POST":
                return await reject(404)
            if headers.get("origin") != self.origin:
                return await reject(403)
            if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                return await reject(415)
            try:
                call = await asyncio.wait_for(request_body(receive), timeout=5)
            except (ValueError, RecursionError, asyncio.TimeoutError, OverflowError):
                return await reject(400)
            scheme, _, token = headers.get("authorization", "").partition(" ")
            status, result = await asyncio.to_thread(
                portal.handle, self, token if scheme.lower() == "bearer" else None, call
            )
            return await respond(send, status, result)
        health = path == "/health" and method == "GET"
        if health:
            request = {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "index_status"}}
        elif path != "/mcp" and environment not in self.environments:
            return await reject(404)
        elif method != "POST":
            return await reject(405, headers=[(b"allow", b"POST")])
        else:
            if headers.get("mcp-protocol-version", VERSION) != VERSION:
                return await reject(400, reason="protocol_version")
            if headers.get("content-type", "").split(";")[0].strip().lower() != "application/json":
                return await reject(415)
            accepted = {t.split(";")[0].strip().lower() for t in headers.get("accept", "").split(",")}
            if not {"application/json", "text/event-stream"} <= accepted:
                return await reject(406)
            try:
                request = await asyncio.wait_for(request_body(receive), timeout=5)
            except OverflowError:
                return await reject(413)
            except (ValueError, RecursionError, asyncio.TimeoutError):
                return await reject(400)
        scheme, _, value = headers.get("authorization", "").partition(" ")
        token = value if scheme.lower() == "bearer" else None
        reply = await asyncio.to_thread(
            gateway.authorized,
            self.environments[environment] if environment else self.paths[0],
            *self.paths[1:],
            os.geteuid(),
            request,
            self.federation,
            token,
            resource=self.resource,
            issuer=self.issuer,
            environment=environment,
        )
        if reply is None:
            return await respond(send, 202)
        if reply.get("error", {}).get("code") == -32001:
            if reply["error"]["message"] == "Access denied":
                return await respond(send, 401, headers=[(b"www-authenticate", self.challenge)])
            return await respond(send, 503)
        if health:
            result = reply.get("result", {})
            if result.get("isError") or not result.get("content"):
                return await respond(send, 503)
            status = json.loads(result["content"][0]["text"])
            return await respond(
                send,
                200,
                {key: status[key] for key in ("last_completed_refresh", "files", "parse_errors", "mode")},
            )
        return await respond(send, 200, reply)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for option in ("db", "audit", "federation"):
        parser.add_argument("--" + option, type=Path, required=True)
    ceiling = parser.add_mutually_exclusive_group(required=True)
    ceiling.add_argument("--policy", type=Path, help="Folder ceiling for the service account")
    ceiling.add_argument(
        "--token-grants-only", action="store_true", help="Let the issuer policy alone decide access"
    )
    parser.add_argument(
        "--environment",
        action="append",
        default=[],
        metavar="NAME=DB",
        help="Serve another graph at /mcp/NAME, such as the commits deployed to prod",
    )
    parser.add_argument("--origin", required=True)
    parser.add_argument("--issuer", required=True)
    parser.add_argument("--port", default=8177, type=int)
    parser.add_argument("--host", default="127.0.0.1", help="Bind address. Keep TLS and rate limits in front")
    parser.add_argument("--concurrency", default=32, type=int, choices=range(1, 257), metavar="1-256")
    parser.add_argument(
        "--review-state",
        type=Path,
        help="Enable the shared review portal with a registered governance database",
    )
    parser.add_argument("--metrics-port", type=int, help="Expose Prometheus metrics on a separate port")
    parser.add_argument("--metrics-host", default="127.0.0.1")
    args = parser.parse_args()
    try:
        import uvicorn

        import_module("depvoyage.identity")
    except ImportError:
        parser.error("Install the http extra before starting the server")
    environments = {}
    for item in args.environment:
        name, separator, location = item.partition("=")
        if not separator or not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,39}", name) or name in environments:
            parser.error("Expected --environment NAME=DB with unique lowercase names")
        environments[name] = Path(location)
    app = Application(
        args.db,
        args.policy,
        args.audit,
        args.federation,
        args.origin,
        args.issuer,
        environments,
        review_state=args.review_state,
    )
    if args.metrics_port:
        metrics.serve(args.db.resolve(), args.metrics_port, args.metrics_host)
    uvicorn.run(
        app,
        host=args.host,
        port=args.port,
        lifespan="off",
        proxy_headers=False,
        access_log=False,
        limit_concurrency=args.concurrency,
        ws="none",
    )


if __name__ == "__main__":
    main()
