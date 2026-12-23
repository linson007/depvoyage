import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

from depvoyage import engine, gateway


@unittest.skipUnless(sys.platform in ("linux", "darwin"), "Unix peer credentials required")
class AccessTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.db = self.root / "test.sqlite"
        self.db.touch(mode=0o600)
        self.policy = self.root / "policy.json"
        self.log = self.root / "audit.jsonl"
        self.address = self.root / "mcp.sock"
        db = sqlite3.connect(self.db)
        engine.index(db, Path(__file__).resolve().parents[1].joinpath("example").resolve())
        self.digest = db.execute("SELECT digest FROM files WHERE path='partners/guide.md'").fetchone()[0]
        db.close()
        self.uid = os.geteuid()
        self.grant(["fulfilment"])
        server = gateway.Gateway(self.address, self.db, self.policy, self.log)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)

    def grant(self, folders):
        self.policy.write_text(json.dumps({"users": {str(self.uid): folders}}))

    def invoke(self, name="analyze_impact", **args):
        request = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": name, "arguments": args},
        }
        notification = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        output = subprocess.check_output(
            [sys.executable, "-m", "depvoyage.gateway", "relay", "--socket", str(self.address)],
            input=json.dumps(notification) + "\n" + json.dumps(request) + "\n",
            text=True,
            timeout=5,
        )
        return json.loads(output)

    def test_live_grants_and_audit(self):
        result = self.invoke(intent="cancel privatequery")
        details = json.loads(result["result"]["content"][0]["text"])
        self.assertTrue(details["evidence"])
        self.assertTrue(all(f["path"].startswith("fulfilment/") for f in details["evidence"]))
        kwargs = {"path": "partners/guide.md", "line": 3, "digest": self.digest}
        self.assertTrue(self.invoke("get_evidence", **kwargs)["result"]["isError"])
        self.grant(["partners"])
        self.assertIn("whole reservations", str(self.invoke("get_evidence", **kwargs)))
        self.grant([])
        self.assertIn("Access denied", str(self.invoke(intent="cancel")))
        events = [json.loads(line) for line in self.log.read_text().splitlines()]
        self.assertEqual(events[-2]["method"], "notifications/initialized")
        self.assertEqual(
            [e["outcome"] for e in events if e["method"] == "tools/call"], ["ok", "error", "ok", "denied"]
        )
        self.assertTrue(all(e["uid"] == self.uid for e in events))
        self.assertNotIn("privatequery", str(events))
        self.assertNotIn(self.digest, str(events))
        self.assertEqual(self.log.stat().st_mode & 0o777, 0o600)

    def test_bad_policy_and_audit_failure(self):
        self.assertTrue(self.invoke(intent="cancel", uid=0)["result"]["isError"])
        for invalid in ("{}", "{", '{"users":{"0":["x"],"0":["y"]}}', '{"users":null}'):
            self.policy.write_text(invalid)
            self.assertIn("error", self.invoke(intent="cancel"))
        for folders in ("orders", ["*"], ["../orders"], [""]):
            self.grant(folders)
            self.assertIn("error", self.invoke(intent="cancel"))
        self.grant(["orders"])
        self.log.chmod(0o644)
        self.assertIn("Audit unavailable", str(self.invoke(intent="cancel")))

    def test_outdated_snapshot_is_unavailable(self):
        db = sqlite3.connect(self.db)
        try:
            with db:
                db.execute("UPDATE metadata SET value='old' WHERE key='extractors'")
        finally:
            db.close()
        reply = self.invoke(intent="order")
        self.assertEqual(reply["error"]["message"], "Index unavailable")
        self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])["outcome"], "error")

    def test_other_user_denied(self):
        result = gateway.authorized(
            self.db, self.policy, self.log, self.uid + 1, {"id": 1, "jsonrpc": "2.0", "method": "tools/list"}
        )
        self.assertIn("error", result)
        self.policy.chmod(0o666)
        self.assertIn("error", self.invoke(intent="inventory"))

    def test_idle_connections_and_rejected_messages(self):
        idle = [gateway.connect(self.address) for _ in range(16)]
        try:
            with gateway.connect(self.address, timeout=2) as conn:
                conn.sendall(b'{"id":1,"jsonrpc":"2.0","method":"ping"}\n')
                self.assertIn(b"result", conn.recv(4096))
            with gateway.connect(self.address, timeout=2) as conn:
                conn.sendall(b"bad\n")
                self.assertIn(b"Invalid request", conn.recv(4096))
            self.assertEqual(json.loads(self.log.read_text().splitlines()[-1])["outcome"], "rejected")
        finally:
            for conn in idle:
                conn.sendall(b'{"method":"notifications/initialized","jsonrpc":"2.0"}\n')
                conn.recv(1)
                conn.close()

    def test_unexpected_failure_is_audited(self):
        from unittest.mock import patch

        with patch.object(engine, "dispatch", side_effect=RuntimeError("sensitive")):
            result = gateway.authorized(self.db, self.policy, self.log, self.uid, {"id": 1, "method": "ping"})
        self.assertIn("error", result)
        self.assertEqual(json.loads(self.log.read_text())["outcome"], "error")
