"""Exercise one checkout and a small shared workspace through the public CLI and MCP."""

import importlib.util
import json
import os
import shlex
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from tests.support import comparable
from depvoyage import gateway, web

API = 'from src.pricing import total\n@app.get("/orders")\ndef read(): return total()\n'
CLIENT = 'import requests\ndef fetch(): return requests.get("http://orders/orders")\n'


def request(number, name, **arguments):
    return dict(jsonrpc="2.0", id=number, method="tools/call", params=dict(name=name, arguments=arguments))


class TeamWorkflow(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(dir="/tmp")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.home = self.root / "private"
        self.shop = self.root / "shop"
        self.orders = self.shop / "orders"
        self.repo(self.orders)
        (self.orders / "src").mkdir()
        (self.orders / "src/pricing.py").write_text("def total(): return 42\n")
        (self.orders / "api.py").write_text(API)

    def repo(self, path):
        path.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(path)], check=True)

    def cli(self, *args, ok=True):
        result = subprocess.run(
            [sys.executable, "-m", "depvoyage", *args, "--home", self.home],
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode == 0, ok, result.stdout + result.stderr)
        return result.stdout

    def init(self, path, *args):
        output = self.cli("init", path, "--yes", "--client", "none", *args)
        self.assertIn("Parse errors 0", self.cli("doctor", path))
        return output

    def config(self, name):
        return json.loads(self.cli("connect", "--workspace", name, "--print"))["mcpServers"]["depvoyage"]

    def team(self):
        for name in ("cart", "support"):
            folder = self.shop / name
            self.repo(folder)
            (folder / "run.py").write_text(CLIENT)
            (folder / "CODEOWNERS").write_text(f"* @shop/{name}\n")
        (self.shop / "private.py").write_text("def unrelated(): pass\n")
        return self.init(self.shop, "--repos-only")

    def test_portable_team_config(self):
        self.team()
        client = self.shop / "cart/run.py"
        client.write_text(CLIENT.replace("http://orders/", "http://orders.internal/"))
        config = self.root / "team.json"

        def setup(hosts):
            config.write_text(json.dumps(dict(repositories=["orders", "cart"], hosts=hosts)))
            return self.init(self.shop, "--team-config", config)

        self.assertIn("Check the caller", setup({"orders.internal": "orders"}))
        self.cli("refresh", "--workspace", "shop")
        args = ("team-review", "--workspace", "shop", "orders/api.py")
        draft = self.cli(*args)
        self.assertIn("cart/run.py", draft)
        self.assertNotIn("support/run.py", draft)
        self.assertNotIn("Check the caller", setup({}))
        self.assertNotIn("cart/run.py", self.cli(*args))
        for bad in (["../orders"], ["."], [], ["missing"], ["orders", "orders"]):
            config.write_text(json.dumps(dict(repositories=bad, hosts={})))
            self.cli("init", self.shop, "--team-config", config, "--yes", ok=False)

    def test_scoped_baseline(self):
        from tests.test_hub import commit

        head = commit(self.orders, 1700000000)
        self.team()
        baseline = self.root / "baseline.json"
        baseline.write_text(
            json.dumps(dict(version=5, environment="prod", repositories={"orders": head, "cart": "b" * 40}))
        )
        args = ("team-review", "--baseline", baseline, "--workspace", "shop", "orders/api.py")
        data = json.loads(self.cli(*args, "--json"))
        self.assertIn("baseline_differences", data["gaps"])
        self.assertEqual(
            [r["status"] for r in data["baseline"]["repositories"]], ["unavailable", "matched", "unlisted"]
        )
        self.assertIn("Shared baseline", self.cli(*args))
        self.cli("--allow", "orders", *args, ok=False)

    def test_team_review(self):
        output = self.team()
        self.assertIn("depvoyage team-review --workspace", output)
        self.assertIn(" -- orders/api.py", output)
        tests = self.orders / "tests"
        tests.mkdir()
        (tests / "test_pricing.py").write_text("def test_total(): pass\n")
        self.cli("refresh", "--workspace", "shop")
        args = ("team-review", "--workspace", "shop", "orders/src/pricing.py")
        draft = self.cli(*args)
        for text in (
            "team:shop/cart",
            "support/run.py:",
            "orders/api.py:",
            "test_pricing.py",
            "No tests were run",
        ):
            self.assertIn(text, draft)
        dashboard = web.Workspace(self.home, demo=False)
        (key,) = dashboard.repos
        query = {"paths": ["orders/src/pricing.py"]}
        review = dashboard.run("change_review", key, args=query)
        self.assertEqual(review["report"]["snapshot"]["files"][0]["state"], "unchanged")
        _, evidence, _ = review["markdown"].split("\n\n", 2)
        self.assertIn("Indexed evidence", evidence)
        self.assertEqual(review["markdown"], draft.rstrip())
        with self.assertRaisesRegex(ValueError, "synchronized graph"):
            dashboard.run("change_review", key, args=dict(query, manifest="{}"))
        report = json.loads(self.cli(*args, "missing.py", "--json"))
        self.assertTrue(report["advisory"])
        self.assertIn("unknown_start", report["gaps"])
        self.assertEqual(report["impact"]["unknown_paths"], ["missing.py"])
        scoped = self.cli("--allow", "orders", *args, "--json")
        self.assertNotIn("cart", scoped)
        self.assertNotIn("support/run.py", scoped)
        self.assertIn("No candidates", self.cli("team-review", "--workspace", "shop", "absent.py"))
        self.cli("enterprise-review", "--workspace", "shop", "orders/api.py", "--expect", "absent", ok=False)

    def test_local_changes_use_live_git_status_and_saved_workspace_scope(self):
        from tests.test_hub import commit

        def git(*args):
            return subprocess.check_output(["git", "-C", str(self.orders), *args])

        (self.orders / "old name.py").write_text("def legacy(): pass\n")
        (self.orders / ".gitignore").write_text("ignored.py\n")
        commit(self.orders, 1700000000)
        self.repo(self.shop / "cart")
        (self.shop / "cart/hidden.py").write_text("pass\n")
        self.init(self.shop, "--only", "orders")
        dashboard = web.Workspace(self.home, demo=False)
        (key,) = dashboard.repos
        self.assertEqual(dashboard.run("local_changes", key)["total"], 0)

        (self.orders / "api.py").write_text(API + "# staged\n")
        git("add", "api.py")
        (self.orders / "api.py").write_text(API + "# unstaged\n")
        (self.orders / "src/pricing.py").unlink()
        git("mv", "old name.py", "new name.py")
        (self.orders / "new file.py").write_text("pass\n")
        (self.orders / "ignored.py").write_text("pass\n")
        before = git("diff", "--cached", "--name-status", "-z")
        result = dashboard.run("local_changes", key)
        self.assertEqual(result["total"], 4)
        self.assertEqual([repo["name"] for repo in result["repositories"]], ["orders"])
        changes = {entry["path"]: entry for entry in result["repositories"][0]["changes"]}
        self.assertEqual(
            {p: (f["code"], f["indexed"]) for p, f in changes.items()},
            {
                "orders/api.py": ("MM", True),
                "orders/src/pricing.py": (" D", True),
                "orders/new name.py": ("R ", False),
                "orders/new file.py": ("??", False),
            },
        )
        self.assertEqual(changes["orders/new name.py"]["previous"], "orders/old name.py")
        self.assertEqual(git("diff", "--cached", "--name-status", "-z"), before)
        for number in range(100):
            (self.orders / f"extra-{number:03}.py").write_text("pass\n")
        first = dashboard.run("local_changes", key)
        last = dashboard.run("local_changes", key, args={"offset": first["next_offset"]})
        self.assertEqual((first["next_offset"], last["previous_offset"], last["next_offset"]), (100, 0, None))
        first_paths = {entry["path"] for entry in first["repositories"][0]["changes"]}
        last_paths = {entry["path"] for entry in last["repositories"][0]["changes"]}
        self.assertTrue(first_paths.isdisjoint(last_paths))
        self.assertEqual(len(first_paths | last_paths), 104)

    def test_team_review_marks_modified_and_missing_selections(self):
        self.team()
        path = self.orders / "api.py"
        for state in ("unchanged", "modified", "missing"):
            with self.subTest(state):
                if state == "modified":
                    path.write_text("def changed(): pass\n")
                elif state == "missing":
                    path.unlink()
                args = ("team-review", "--workspace", "shop", "orders/api.py")
                report = json.loads(self.cli(*args, "--json"))
                self.assertEqual(report["snapshot"]["files"][0]["state"], state)
                self.assertEqual("working_tree_changed" in report["gaps"], state != "unchanged")
                self.assertEqual(report["impact"]["totals"]["services"], 2)
                self.assertEqual("WARNING" in self.cli(*args), state != "unchanged")

    def test_compact_connect(self):
        self.team()
        config = json.loads(self.cli("connect", "--workspace", "shop", "--compact", "--print"))
        self.assertEqual(config["mcpServers"]["depvoyage"]["args"][-1], "--compact")

    def test_compact_stdio(self):
        self.team()
        cfg = self.config("shop")
        dashboard = web.Workspace(self.home, demo=False)
        (key,) = dashboard.repos
        calls = [
            dict(jsonrpc="2.0", id=1, method="tools/list"),
            request(2, "workspace_report", section="guide"),
            request(3, "list_symbols", query="total"),
            request(4, "find_symbol", symbol="total"),
        ]
        output = subprocess.check_output(
            [cfg["command"], *cfg["args"], "--compact"],
            text=True,
            timeout=30,
            input="".join(json.dumps(call) + "\n" for call in calls),
        )
        listing, guide, symbols, rejected = map(json.loads, output.splitlines())
        names = {t["name"] for t in listing["result"]["tools"]}
        self.assertEqual(len(names), 12)
        self.assertIn("locate_code", names)
        self.assertIn("review_change", names)
        self.assertIn("impact_summary", names)
        self.assertNotIn("find_symbol", names)
        self.assertEqual(rejected["error"]["code"], -32602)
        for response, call in zip([guide, symbols], calls[1:3]):
            name = call["params"]["name"]
            args = call["params"]["arguments"]
            value = json.loads(response["result"]["content"][0]["text"])
            self.assertEqual(comparable(value), comparable(dashboard.run(name, key, args=args)))
            flag, param = next(iter(args.items()))
            self.assertEqual(
                comparable(value),
                comparable(json.loads(self.cli(name, "--workspace", key, "--" + flag, param))),
            )

    def test_one_checkout(self):
        self.init(self.orders)
        services = json.loads(self.cli("list_services", "--workspace", "orders"))["services"]
        self.assertEqual([(s["service"], s["files"]) for s in services], [("orders", 2)])
        cfg = self.config("orders")
        db = Path(cfg["args"][-2])
        self.assertEqual(db.stat().st_mode & 0o077, 0)
        db.chmod(0o644)  # Simulate a managed index created by a previous release.
        calls = [
            dict(jsonrpc="2.0", id=1, method="initialize", params={}),
            dict(jsonrpc="2.0", method="notifications/initialized"),
            request(2, "index_status"),
            request(3, "impact_summary", path="src/pricing.py"),
            request(4, "python_impact", path="src/pricing.py", symbol="total"),
        ]
        output = subprocess.check_output(
            [cfg["command"], *cfg["args"]],
            cwd=self.orders,
            text=True,
            timeout=30,
            input="".join(json.dumps(call) + "\n" for call in calls),
        )
        hello, *answers = map(json.loads, output.splitlines())
        self.assertEqual(hello["result"]["serverInfo"]["name"], "depvoyage")
        status, impact, symbol = [json.loads(r["result"]["content"][0]["text"]) for r in answers]
        self.assertEqual(status["files"], 2)
        self.assertEqual(impact["groups"], [])
        self.assertEqual(impact["totals"]["own_service_files"], 1)
        self.assertIn(("api.py", 3), [(e["path"], e["line"]) for e in impact["own_service_evidence"]])
        self.assertEqual(symbol["referencing_files"], ["api.py"])
        (self.orders / "api.py").write_text("def broken(\n")
        self.assertIn("Parse errors 1", self.cli("refresh", self.orders, "--repo", "."))
        self.assertEqual(db.stat().st_mode & 0o077, 0)
        self.cli("doctor", self.orders, ok=False)
        (self.orders / "api.py").write_text(API)
        self.cli("refresh", self.orders)
        self.assertIn("Parse errors 0", self.cli("doctor", self.orders))

    def test_leaf_service_and_nested_checkout(self):
        (self.orders / "api.py").unlink()
        child = self.orders / "tools" / "audit"
        self.repo(child)
        (child / "main.py").write_text("def audit(): pass\n")
        self.init(self.orders)
        services = json.loads(self.cli("list_services", "--workspace", "orders"))["services"]
        self.assertEqual({s["root"] for s in services}, {"", "tools/audit/"})
        result = json.loads(self.cli("impact_summary", "--workspace", "orders", "--service", "orders"))
        self.assertEqual(result["status"], "ok")
        self.assertEqual(result["seeds"], 1)

    def test_team_refresh(self):
        self.team()

        def impact():
            return json.loads(
                self.cli("impact_summary", "--workspace", "shop", "--path", "orders/src/pricing.py")
            )

        before = impact()
        self.assertEqual([g["owners"] for g in before["groups"]], [["team:shop/cart"], ["team:shop/support"]])
        self.assertEqual(json.loads(self.cli("index_status", "--workspace", "shop"))["files"], 6)
        dashboard = web.Workspace(self.home, demo=False)
        (key,) = dashboard.repos
        data = dashboard.run("service_map", key, args={"root": "orders/"})
        self.assertEqual([s["service"] for s in data["dependents"]], ["cart", "support"])
        (self.shop / "cart/run.py").unlink()
        (self.shop / "support/run.py").write_text(CLIENT.replace("/orders/orders", "/orders/new"))
        self.cli("refresh", self.shop, "--repo", "cart")
        self.assertEqual([g["service"] for g in impact()["groups"]], ["support"])
        self.cli("refresh", self.shop, "--repo", "support")
        self.assertEqual(impact()["groups"], [])
        (self.orders / "api.py").write_text(API.replace("/orders", "/new"))
        self.cli("refresh", self.shop, "--repo", "orders")
        after = impact()
        self.assertEqual([g["service"] for g in after["groups"]], ["support"])
        self.home = self.root / "rebuilt"
        self.init(self.shop, "--repos-only")
        rebuilt = impact()
        for result in (rebuilt, after):
            info = result["snapshot_info"]
            for name in ("indexed_at", "generation"):
                self.assertEqual(info.pop(name), result["analysis"][name])
            self.assertTrue(info.pop("analyzed_at"))
            self.assertTrue(result["analysis"].pop("indexed_at"))
            self.assertTrue(result["analysis"].pop("generation"))
        self.assertEqual(rebuilt, after)

    def test_dashboard_cli_and_mcp_agree(self):
        self.team()
        dashboard = web.Workspace(self.home, demo=False)
        (key,) = dashboard.repos
        cfg = self.config("shop")
        files = json.loads(self.cli("list_files", "--workspace", key, "--folder", "orders"))
        self.assertEqual(
            comparable(files), comparable(dashboard.run("list_files", key, args={"folder": "orders"}))
        )
        self.assertEqual(files["total"], 2)
        first, second = files["files"]
        path = second["path"]
        detail = dashboard.run("file_review", key, args={"path": path, "digest": second["digest"]})
        self.assertEqual(detail["source"]["untrusted_lines"][0], "def total(): return 42")
        self.assertEqual(
            comparable(detail["impact"]),
            comparable(json.loads(subprocess.check_output(shlex.split(detail["cli"])))),
        )
        paths = [path, first["path"], path, "missing.py"]
        changed = dashboard.run("impact_summary", key, args={"paths": paths})
        self.assertEqual(changed["totals"]["services"], 2)
        self.assertFalse(changed["complete"])
        self.assertEqual(changed["unknown_paths"], ["missing.py"])
        self.assertEqual(changed["changed_services"], ["orders"])
        flags = [arg for p in paths for arg in ("--paths", p)]
        self.assertEqual(
            comparable(changed),
            comparable(json.loads(self.cli("impact_summary", "--workspace", key, *flags))),
        )
        calls = [
            request(1, "list_files", folder="orders"),
            request(2, "impact_summary", paths=paths),
            request(3, "impact_summary", path=path, limit=10, offset=0),
        ]
        output = subprocess.check_output(
            [cfg["command"], *cfg["args"]],
            text=True,
            timeout=30,
            input="".join(json.dumps(call) + "\n" for call in calls),
        )
        replies = [
            json.loads(json.loads(line)["result"]["content"][0]["text"]) for line in output.splitlines()
        ]
        self.assertEqual(comparable(replies), comparable([files, changed, detail["impact"]]))
        (self.orders / "src/pricing.py").write_text("def total(): return 45\n")
        self.cli("refresh", self.shop, "--repo", "orders")
        with self.assertRaisesRegex(ValueError, "changed"):
            dashboard.run("file_review", key, args={"path": path, "digest": second["digest"]})

    def test_dashboard_git_scope_survives_cli_refresh(self):
        (self.shop / "loose.py").write_text("def private(): pass")
        dashboard = web.Workspace(self.home, demo=False)
        key = dashboard.run("add", value=str(self.shop), args={"repos_only": True})["key"]
        self.assertEqual(dashboard.run("list_files", key)["total"], 2)
        self.repo(self.shop / "cart")
        (self.shop / "cart/run.py").write_text(CLIENT)
        self.cli("refresh", self.shop)
        files = dashboard.run("list_files", key)
        self.assertEqual(files["total"], 3)
        self.assertNotIn("loose.py", str(files))
        self.cli("init", self.shop, "--only", "orders", "--yes", "--client", "none")
        with self.assertRaisesRegex(ValueError, "already saved"):
            dashboard.run("add", value=str(self.shop), args={"repos_only": True})
        self.assertEqual(dashboard.run("list_files", key)["total"], 2)

    @unittest.skipUnless(
        importlib.util.find_spec("jwt") and importlib.util.find_spec("cryptography"), "identity extra"
    )
    def test_ten_readers(self):
        from benchmarks.benchmark_team import credentials

        self.team()
        db = Path(self.config("shop")["args"][-2])
        address, log, policy = [self.root / p for p in ("gateway.sock", "audit", "policy")]
        folders = ["orders", "cart", "support"]
        policy.write_text(json.dumps({"users": {str(os.getuid()): folders}}))
        issuer, tokens = credentials(self.root, 10, folders, 0)
        grants = json.loads(issuer.read_text())
        for i in range(10):
            grants["subjects"][f"user{i}"] = folders if i < 5 else folders[:2]
        issuer.write_text(json.dumps(grants))
        barrier = threading.Barrier(10, timeout=20)

        def read(i):
            call = request(i, "impact_summary", path="orders/src/pricing.py")
            barrier.wait()
            with gateway.connect(address) as conn, conn.makefile("rb") as reader:
                conn.sendall(f"Bearer {tokens[i]}\n{json.dumps(call)}\n".encode())
                reply = json.loads(reader.readline())
            self.assertEqual(reply["id"], i)
            body = reply["result"]["content"][0]["text"]
            if i >= 5:
                self.assertNotIn("support", body)
            return [g["service"] for g in json.loads(body)["groups"]]

        with gateway.Gateway(address, db, policy, log, issuer) as server:
            thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            try:
                with ThreadPoolExecutor(10) as pool:
                    self.assertEqual(
                        list(pool.map(read, range(10))), [["cart", "support"]] * 5 + [["cart"]] * 5
                    )
            finally:
                server.shutdown()
                thread.join(5)
        events = list(map(json.loads, log.read_text().splitlines()))
        self.assertEqual(len(events), 10)
        self.assertEqual(len({event["caller_id"] for event in events}), 10)
