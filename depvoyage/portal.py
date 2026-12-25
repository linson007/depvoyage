"""Restricted portal transport. No private dashboard actions or filesystem arguments."""

import os
import sqlite3
import time
from contextlib import closing
from pathlib import Path

from depvoyage import gateway, governance, identity

ASSETS = {
    "/review": ("web.portal.html", "text/html"),
    "/review/app.js": ("web.portal.js", "text/javascript"),
    "/review/style.css": ("web.css", "text/css"),
}


async def asset(send, path):
    file, mime = ASSETS[path]
    data = Path(__file__).with_name(file).read_bytes()
    headers = [
        (b"content-type", (mime + "; charset=utf-8").encode()),
        (b"cache-control", b"no-store"),
        (b"referrer-policy", b"no-referrer"),
        (b"x-content-type-options", b"nosniff"),
        (
            b"content-security-policy",
            b"default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'; object-src 'none'",
        ),
    ]
    await send({"type": "http.response.start", "status": 200, "headers": headers})
    await send({"type": "http.response.body", "body": data})


def handle(app, token, call):
    started = time.monotonic()
    path, policy, audit = app.paths
    uid = os.geteuid()
    action = call["method"]
    principal = {
        "transport": "review",
        "action": action
        if action in ("registry", "record", "impact_summary", "search_code", "file_at", "export", "baseline")
        else "other",
    }

    def log(outcome):
        gateway.audit(audit, uid, {}, outcome, time.monotonic() - started, principal)

    try:
        scopes = set()
        allowed, tools = gateway.permission(
            identity.verify(
                app.federation,
                token,
                gateway.check_file,
                gateway.unique,
                resource=app.resource,
                issuer=app.issuer,
                principal=principal,
                scopes_out=scopes,
            )
        )
        if policy is not None:
            ceiling, permitted = gateway.grants(policy, uid)
            tools.intersection_update(permitted)
            allowed = gateway.validated(gateway.narrow(ceiling, allowed))
        writable = "depvoyage:review" in scopes
        if action == "record" and not writable:
            raise PermissionError
        params = call.get("params", {})
        if not isinstance(params, dict):
            raise ValueError
        gateway.check_file(path.stat(), private=True)
        with (
            governance.store(app.review_state, write=action == "record") as state,
            closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=5)) as db,
        ):
            db.set_progress_handler(lambda: time.monotonic() - started > 20, 10000)
            result = governance.review(
                state, db, allowed, tools, principal["caller_id"], writable, action, params
            )
            log("ok")
        return 200, result
    except PermissionError:
        status = 403
    except (ValueError, TypeError, KeyError, RecursionError):
        status = 400
    except Exception:
        status = 503
    try:
        log("denied" if status == 403 else "error")
    except OSError:
        status = 503
    return status, {"error": "Review unavailable"}
