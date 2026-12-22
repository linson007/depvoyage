import importlib.util
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

import engine
import gateway

INSTALLED = importlib.util.find_spec("jwt") and importlib.util.find_spec("cryptography")


@unittest.skipUnless(INSTALLED, "Install requirements-identity.txt")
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
            engine.index(db, Path(__file__).with_name("example"))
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

    def write_policy(self, key):
        import jwt

        public = jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key(), as_dict=True)
        public["kid"] = "current"
        self.issuer.write_text(
            json.dumps(
                {
                    "issuer": "https://id.example",
                    "audience": "depvoyage",
                    "subjects": {"alice": ["fulfilment", "shipping"], "bob": ["shipping"]},
                    "jwks": {"keys": [public]},
                }
            )
        )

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
                    gateway.__file__,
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
