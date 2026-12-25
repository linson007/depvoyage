"""Shared release workflow with disposable, separately authorized readers."""

import asyncio
import hashlib
import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from depvoyage import engine, governance, http_gateway, web

ORIGIN = "https://graph.example"
ISSUER = "https://id.example"
READ = "depvoyage:read"
WRITE = READ + " depvoyage:review"


def caller(name):
    return hashlib.sha256(json.dumps([ISSUER, name]).encode()).hexdigest()


def fixture(home):
    root = home / "src"
    root.mkdir()
    web.sample(root)
    graph = home / "graph.sqlite"
    graph.touch(mode=0o600)
    repos = {}
    with closing(sqlite3.connect(graph)) as db, db:
        engine.index(db, root, code=True)
        for i, name in enumerate(("orders", "shipping", "warehouse", "partners")):
            revision = str(i + 1) * 40
            db.execute("INSERT OR REPLACE INTO revisions VALUES(?,?)", (name + "/", revision))
            repos[name] = dict(
                revision=revision, owner="team:" + name, domain="commerce", reviewers=[caller(name)]
            )
        db.executemany(
            "INSERT OR REPLACE INTO metadata VALUES(?,?)",
            {
                "hub_manifest": json.dumps(
                    {
                        name: [i, entry["revision"], str(i) * 64]
                        for i, (name, entry) in enumerate(repos.items(), 1)
                    }
                ),
                "hub_environment": "prod",
                "mode": "hub",
                "hub_synced_at": governance.stamp(),
                "hub_sequence": "4",
            }.items(),
        )
    repos["shipping"]["observations"] = [
        dict(
            artifact="dispatch-v2",
            reference="trace-12",
            start="2026-01-01T01:00:00Z",
            end="2026-01-01T02:00:00Z",
        )
    ]
    plan = dict(
        version=1,
        base="a" * 40,
        head="1" * 40,
        change="orders",
        repositories=repos,
        environment="prod",
        max_sync_age_seconds=3600,
        paths=["orders/api.py"],
    )
    state = home / "governance.sqlite"
    governance.register(state, plan)
    return graph, state, plan


def application(home):
    import jwt
    from cryptography.hazmat.primitives.asymmetric import rsa

    graph, state, plan = fixture(home)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    federation = home / "issuer.json"
    subjects = {name: [name] for name in plan["repositories"]}
    subjects["lead"] = list(plan["repositories"])
    subjects["partial"] = ["orders/tests"]
    subjects["limited"] = {"folders": ["orders"], "tools": ["impact_summary"]}
    federation.write_text(
        json.dumps(
            dict(
                issuer=ISSUER,
                audience=ORIGIN + "/mcp",
                subjects=subjects,
                jwks={
                    "keys": [
                        dict(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True), kid="k")
                    ]
                },
            )
        )
    )
    policy = home / "uid.json"
    policy.write_text(json.dumps({"users": {str(os.geteuid()): list(plan["repositories"])}}))
    app = http_gateway.Application(
        graph, policy, home / "audit", federation, ORIGIN, ISSUER, review_state=state
    )

    def sign(name, scope=WRITE):
        now = int(time.time())
        return jwt.encode(
            dict(
                iss=ISSUER,
                aud=ORIGIN + "/mcp",
                sub=name,
                iat=now,
                exp=now + 600,
                client_id="demo",
                jti="fixture",
                scope=scope,
            ),
            key,
            algorithm="RS256",
            headers={"kid": "k", "typ": "at+jwt"},
        )

    return app, sign, plan


def request(app, token, method="registry", params=None, origin=ORIGIN):
    frames = []

    async def receive():
        return {
            "type": "http.request",
            "body": json.dumps(dict(jsonrpc="2.0", method=method, params=params or {})).encode(),
        }

    async def send(frame):
        frames.append(frame)

    headers = [
        (b"host", b"graph.example"),
        (b"origin", origin.encode()),
        (b"content-type", b"application/json"),
        (b"authorization", b"Bearer " + token.encode()),
    ]
    asyncio.run(app(dict(type="http", method="POST", path="/review/api", headers=headers), receive, send))
    return frames[0]["status"], json.loads(frames[1]["body"] or b"{}")


@unittest.skipUnless(
    importlib.util.find_spec("jwt") and importlib.util.find_spec("cryptography"), "identity extra"
)
class Portal(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name)
        self.app, self.sign, self.plan = application(self.home)
        self.graph, self.policy, self.audit = self.app.paths
        self.state = self.app.review_state

    def test_boundaries(self):
        token = self.sign("orders")
        for invalid in (
            "",
            self.sign("partial"),
            self.sign("unknown"),
            self.sign("orders", "depvoyage:review"),
        ):
            self.assertEqual(request(self.app, invalid)[0], 403)
        self.assertEqual(request(self.app, token, origin="https://other.example")[0], 403)
        self.assertEqual(request(self.app, token, "refresh")[0], 403)
        for method, params in [
            ("registry", {}),
            ("baseline", {}),
            ("impact_summary", {"paths": ["orders/api.py"]}),
            ("export", {"paths": ["orders/api.py"]}),
            ("search_code", {"query": "cancel"}),
        ]:
            status, data = request(self.app, token, method, params)
            self.assertEqual(status, 200)
            for secret in ("shipping", "warehouse", "dispatch-v2", "partners"):
                self.assertNotIn(secret, json.dumps(data))
        self.assertEqual(
            request(self.app, token, "file_at", dict(path="shipping/listener.py", revision_id="2" * 40))[0],
            400,
        )
        self.assertEqual(request(self.app, self.sign("limited"), "search_code", dict(query="cancel"))[0], 403)
        self.policy.write_text(json.dumps({"users": {str(os.geteuid()): ["shipping"]}}))
        self.assertEqual(request(self.app, token)[0], 403)
        self.assertNotIn(token, self.audit.read_text())

    def gate(self, head="1" * 40):
        run = subprocess.run(
            [
                sys.executable,
                "-m",
                "depvoyage.governance",
                "--state",
                self.state,
                "gate",
                "--graph",
                self.graph,
                "--version",
                "1",
                "--base",
                "a" * 40,
                "--head",
                head,
            ],
            capture_output=True,
            text=True,
        )
        self.assertNotIn("shipping", run.stdout)
        self.assertIn(run.returncode, (0, 2), run.stderr)
        result = json.loads(run.stdout)
        self.assertEqual(run.returncode, 0 if result["decision"] == "pass" else 2)
        return result["decision"]

    def test_concurrent_writers_and_restore(self):
        token = self.sign("orders")
        args = dict(repo="orders", version=1, serial=0, stage="in progress", bundle="1" * 64)

        def submit(n):
            return request(self.app, token, "record", dict(args, evidence=f"run {n}"))[0]

        with ThreadPoolExecutor(max_workers=4) as pool:
            self.assertEqual(sorted(pool.map(submit, range(4))), [200, 400, 400, 400])
        backup = self.home / "recovered.sqlite"
        backup.touch(mode=0o600)
        with closing(sqlite3.connect(self.state)) as source, closing(sqlite3.connect(backup)) as dest:
            source.backup(dest)
        self.app.review_state = backup
        restored = request(self.app, token)[1]["repositories"][0]
        self.assertEqual(len(restored["history"]), 1)
        self.assertEqual(restored["history"][0]["serial"], 1)
        self.assertEqual(
            request(self.app, token, "record", dict(args, serial=1, bundle="9" * 64, evidence="stale"))[0],
            400,
        )
        self.app.review_state = None
        self.assertEqual(request(self.app, token)[0], 404)

    def test_operator_registration(self):
        plan = self.home / "release.json"
        args = [sys.executable, "-m", "depvoyage.governance", "--state", self.state]
        for change in (
            dict(version=1),
            dict(version=2, head="0" * 40),
            dict(version=2, paths=["orders/../cart/api.py"]),
        ):
            plan.write_text(json.dumps(dict(self.plan, **change)))
            self.assertEqual(subprocess.run(args + ["register", plan], capture_output=True).returncode, 2)
        plan.write_text(json.dumps(dict(self.plan, version=2)))
        self.assertEqual(json.loads(subprocess.check_output(args + ["register", plan])), {"registered": 2})
        self.assertEqual(json.loads(subprocess.check_output(args + ["show"]))["version"], 2)
        self.assertEqual(
            json.loads(subprocess.check_output(args + ["history", "orders", "--version", "2"])), []
        )
        workspace = web.Workspace(self.home, demo=False, shared=self.graph, review_state=self.state)
        status = workspace.run("governance_status", "shared")
        self.assertEqual(status["decision"], "hold")
        self.assertEqual(set(status["pending"]), set(self.plan["repositories"]))
        with self.assertRaises(ValueError):
            workspace.run("governance_status", "demo")
        with self.assertRaises(ValueError):
            web.Workspace(self.home, demo=False, shared=self.graph).run("governance_status", "shared")

    def test_history_and_gate(self):
        self.assertEqual(self.gate(), "hold")
        args = dict(
            repo="orders", stage="verified", evidence="test record 102", version=1, serial=0, bundle="1" * 64
        )
        for token in (self.sign("lead"), self.sign("orders", READ), self.sign("shipping")):
            self.assertEqual(request(self.app, token, "record", args)[0], 403)
        token = self.sign("orders")
        with patch("depvoyage.gateway.audit", side_effect=OSError()):
            self.assertEqual(request(self.app, token, "record", args)[0], 503)
        self.assertFalse(request(self.app, token)[1]["repositories"][0]["history"])
        self.assertEqual(request(self.app, token, "record", dict(args, evidence=""))[0], 400)
        for index, name in enumerate(self.plan["repositories"], 1):
            self.assertEqual(
                request(self.app, self.sign(name), "record", dict(args, repo=name, bundle=str(index) * 64))[
                    0
                ],
                200,
            )
        self.assertEqual(request(self.app, token, "record", args)[0], 400)
        self.assertEqual(self.gate(), "pass")
        self.assertEqual(self.gate("b" * 40), "hold")
        with closing(sqlite3.connect(self.graph)) as db, db:
            db.execute(
                "UPDATE metadata SET value=replace(value,?,?) WHERE key='hub_manifest'", ("1" * 64, "9" * 64)
            )
        self.assertEqual(self.gate(), "hold")
        self.assertFalse(request(self.app, token)[1]["repositories"][0]["history"][0]["current"])
        with closing(sqlite3.connect(self.graph)) as db, db:
            db.execute("UPDATE metadata SET value='2000-01-01T00:00:00+00:00' WHERE key='hub_synced_at'")
        self.assertEqual(self.gate(), "hold")
        self.assertEqual(
            request(self.app, token, "record", dict(args, serial=1, stage="blocked", bundle="9" * 64))[0], 200
        )
        self.assertEqual(
            [r["stage"] for r in request(self.app, token)[1]["repositories"][0]["history"]],
            ["blocked", "verified"],
        )
        with self.assertRaises(ValueError):
            governance.register(self.state, self.plan)
        governance.register(self.state, dict(self.plan, version=2))
        self.assertEqual(request(self.app, token, "record", args)[0], 403)
        self.assertFalse(request(self.app, token)[1]["repositories"][0]["history"])
        self.assertNotIn("test record", self.audit.read_text())
