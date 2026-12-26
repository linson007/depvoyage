import importlib.util
import json
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import closing
from pathlib import Path

from depvoyage import engine, gateway

INSTALLED = importlib.util.find_spec("jwt") and importlib.util.find_spec("cryptography")


@unittest.skipUnless(INSTALLED, "Install requirements/identity.txt")
class Federation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography.hazmat.primitives.asymmetric import rsa

        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.rotated = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        directory = Path(temp.name)
        self.policy = directory / "policy.json"
        self.policy.write_text(json.dumps({"users": {str(os.getuid()): ["orders", "fulfilment"]}}))
        self.issuer = directory / "issuer.json"
        self.token_file = directory / "token"
        self.token_file.touch(mode=0o600)
        self.db = directory / "test.sqlite"
        self.db.touch(mode=0o600)
        with sqlite3.connect(self.db) as db:
            engine.index(db, Path(__file__).resolve().parents[1].joinpath("example"))
        db.close()
        self.audit = directory / "audit.jsonl"
        self.address = directory / "mcp.sock"
        self.request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "analyze_impact", "arguments": {"intent": "cancel"}},
        }
        self.write_policy(self.key)

    def public_key(self, key, kid):
        import jwt

        public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        public["kid"] = kid
        return public

    def write_policy(self, key):
        self.publish(self.public_key(key, "current"))

    def publish(self, *keys):
        pending = self.issuer.with_suffix(".tmp")
        pending.write_text(
            json.dumps(
                {
                    "issuer": "https://id.example",
                    "audience": "depvoyage",
                    "subjects": {"alice": ["fulfilment", "shipping"], "bob": ["shipping"]},
                    "jwks": {"keys": keys},
                }
            )
        )
        pending.replace(self.issuer)

    def sign(self, key=None, typ="at+jwt", kid="current", **claims):
        import jwt

        now = int(time.time())
        payload = {
            "iss": "https://id.example",
            "aud": "depvoyage",
            "sub": "alice",
            "iat": now,
            "exp": now + 300,
            "scope": "depvoyage:read",
            "client_id": "test",
            "jti": "fixture",
        }
        payload.update(claims)
        return jwt.encode(payload, key or self.key, algorithm="RS256", headers={"typ": typ, "kid": kid})

    def access(self, token):
        return gateway.authorized(
            self.db, self.policy, self.audit, os.getuid(), self.request, self.issuer, token
        )

    def test_lifetime_and_revocation(self):
        policy = json.loads(self.issuer.read_text())
        for rule in ({"revoked_jti": ["fixture"]}, {"max_token_seconds": 120}):
            self.issuer.write_text(json.dumps(dict(policy, **rule)))
            self.assertIn("error", self.access(self.sign()))
        self.assertIn("result", self.access(self.sign(exp=int(time.time()) + 60)))

    def test_deny_without_grant(self):
        for token in [
            None,
            "bad",
            self.sign(typ="JWT"),
            self.sign(sub="missing"),
            self.sign(sub="bob"),
            self.sign(iss="https://wrong.example"),
            self.sign(aud="other"),
            self.sign(exp=1),
            self.sign(iat=int(time.time()) + 1800),
            self.sign(scope="other"),
            self.sign(kid="other"),
            self.sign(self.rotated),
        ]:
            self.assertIn("error", self.access(token))
        self.assertNotIn("alice", self.audit.read_text())

    def test_issuer_rollover(self):
        current = self.public_key(self.key, "current")
        successor = self.public_key(self.rotated, "next")
        old = self.sign()
        new = self.sign(self.rotated, kid="next", jti="renewed")
        outcomes = []

        def check(token, allowed):
            response = self.access(token)
            if allowed:
                result = json.dumps(response["result"])
                self.assertIn("fulfilment", result)
                self.assertNotIn("orders/", result)
                self.assertNotIn("shipping/", result)
            else:
                self.assertEqual(response, gateway.failure(self.request, "Access denied"))
            outcomes.append("ok" if allowed else "denied")

        check(old, True)
        check(new, False)
        self.publish(current, successor)
        check(old, True)
        check(new, True)
        check(self.sign(kid="next"), False)

        self.publish(successor)
        check(old, False)
        check(new, True)

        # Failed policy updates must never reuse a previously trusted key.
        self.publish(successor, successor)
        check(new, False)
        self.publish(dict(successor, key_ops="verify"))
        check(new, False)
        self.issuer.write_text("{")
        check(new, False)
        self.issuer.unlink()
        check(new, False)

        self.publish(dict(successor, key_ops=["verify"]))
        check(old, False)
        check(new, True)
        audit = self.audit.read_text()
        self.assertEqual([json.loads(line)["outcome"] for line in audit.splitlines()], outcomes)
        for sensitive in (old, new, "alice", "renewed"):
            self.assertNotIn(sensitive, audit)

    def test_relay_and_rotation(self):
        server = gateway.Gateway(self.address, self.db, self.policy, self.audit, self.issuer)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

        def invoke():
            data = subprocess.check_output(
                [
                    sys.executable,
                    "-m",
                    "depvoyage.gateway",
                    "relay",
                    "--socket",
                    str(self.address),
                    "--token-file",
                    str(self.token_file),
                    "--service-uid",
                    str(os.getuid()),
                ],
                input=json.dumps(self.request) + "\n",
                text=True,
                timeout=5,
            )
            return json.loads(data)

        token = self.sign()
        self.token_file.write_text(token)
        result = invoke()
        self.assertIn("fulfilment", str(result))
        self.assertNotIn("orders/", str(result))
        self.assertNotIn("shipping/", str(result))
        self.write_policy(self.rotated)
        self.assertIn("error", invoke())
        self.token_file.write_text(self.sign(self.rotated))
        self.assertIn("result", invoke())
        self.assertNotIn(token, self.audit.read_text())

    def test_stateless_http_resource(self):
        import asyncio

        from depvoyage.http_gateway import DISCOVERY, Application

        origin = "https://graph.example"
        resource = origin + "/mcp"
        app = Application(self.db, self.policy, self.audit, self.issuer, origin, "https://id.example")

        def send_request(token=None, path="/mcp", method="POST", body=None, extra=()):
            frames = []

            async def receive():
                return {
                    "type": "http.request",
                    "body": body if body is not None else json.dumps(self.request).encode(),
                }

            async def send(frame):
                frames.append(frame)

            headers = [
                (b"host", b"graph.example"),
                (b"accept", b"application/json, text/event-stream"),
                (b"content-type", b"application/json"),
                *extra,
            ]
            if token:
                headers.append((b"authorization", b"Bearer " + token.encode()))
            asyncio.run(
                app({"type": "http", "method": method, "path": path, "headers": headers}, receive, send)
            )
            return frames[0]["status"], dict(frames[0]["headers"]), frames[1]["body"]

        status, headers, _ = send_request()
        self.assertEqual(status, 401)
        self.assertIn(b"resource_metadata", headers[b"www-authenticate"])
        self.assertEqual(
            json.loads(send_request(path=DISCOVERY + "/mcp", method="GET")[2])["resource"], resource
        )
        self.assertEqual(send_request(method="GET")[0], 405)
        self.assertEqual(send_request(self.sign())[0], 401)
        policy = json.loads(self.issuer.read_text())
        policy["audience"] = resource
        self.issuer.write_text(json.dumps(policy))
        token = self.sign(aud=resource)
        self.assertEqual(send_request(path="/health", method="GET")[0], 401)
        status, _, body = send_request(token, path="/health", method="GET")
        self.assertEqual(status, 200)
        self.assertEqual(set(json.loads(body)), {"files", "parse_errors", "mode", "last_completed_refresh"})
        status, _, output = send_request(token)
        self.assertEqual(status, 200)
        self.assertIn(b"fulfilment", output)
        self.assertNotIn(b"shipping/", output)
        self.assertNotIn(b"orders/", output)
        self.assertEqual(
            send_request(token, body=b'{"jsonrpc":"2.0","method":"notifications/initialized"}')[0], 202
        )
        self.assertEqual(send_request(token, extra=[(b"origin", b"https://unrelated.example")])[0], 403)
        self.assertEqual(send_request(token, extra=[(b"authorization", b"Bearer other")])[0], 400)
        self.assertEqual(send_request(token, extra=[(b"mcp-protocol-version", b"unknown")])[0], 400)
        self.assertEqual(send_request(token, body=b"x" * 65537)[0], 413)
        self.assertEqual(send_request(token, body=b"[]")[0], 400)
        # An environment serves its own graph with the same grants. Unknown names are refused.
        other = self.db.with_name("prod.sqlite")
        shutil.copy(self.db, other)
        with closing(sqlite3.connect(other)) as db, db:
            db.execute("DELETE FROM edges")
        self.assertEqual(send_request(token, path="/mcp/prod")[0], 404)
        app.environments = {"prod": other.resolve()}
        status, _, body = send_request(token, path="/mcp/prod")
        self.assertEqual(status, 200)
        self.assertNotIn(b"shipping/", body)
        self.assertNotEqual(body, output)
        from tests.support import comparable
        def payload(response):
            envelope=json.loads(response)
            item=envelope["result"]["content"][0]
            item["text"]=comparable(json.loads(item["text"]))
            return envelope
        self.assertEqual(payload(send_request(token)[2]),payload(output))
        self.assertEqual(send_request(token, path="/mcp/stage")[0], 404)
        self.assertEqual(send_request(path="/mcp/prod")[0], 401)
        self.assertIn('"environment": "prod"', self.audit.read_text())
        policy["subjects"] = {}
        self.issuer.write_text(json.dumps(policy))
        self.assertEqual(send_request(token)[0], 401)
        self.assertNotIn(token, self.audit.read_text())
        entries = [json.loads(line) for line in self.audit.read_text().splitlines()]
        self.assertTrue(any(row["outcome"] == "rejected" for row in entries))
        self.assertTrue(any(row.get("caller_id") and row["outcome"] == "ok" for row in entries))
        self.assertNotIn("alice", self.audit.read_text())
