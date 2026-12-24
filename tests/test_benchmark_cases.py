"""Case mining proposes pairs; only reviewed ones can be scored."""

import importlib.util
import subprocess
import tempfile
import unittest
from pathlib import Path

from benchmarks import benchmark_cases as cases
from tests.test_hub import commit


class Cases(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.repo = Path(folder.name, "shop").resolve()
        self.repo.mkdir()

    def write(self, name, body, stamp, message):
        (self.repo / name).write_text(body)
        sha = commit(self.repo, stamp)
        settings = ["-c", "user.name=T", "-c", "user.email=t@example.org", "-c", "commit.gpgsign=false"]
        subprocess.run(
            ["git", "-C", str(self.repo), *settings, "commit", "-q", "--amend", "-m", message], check=True
        )
        return (
            subprocess.check_output(["git", "-C", str(self.repo), "rev-parse", "HEAD"], text=True).strip()
            or sha
        )

    def test_mine_pairs_a_fix_with_its_cause_and_a_control(self):
        at = 1_700_000_000
        self.write("a.py", "def a():\n    return 1\n", at, "start")
        self.write("b.py", "def b():\n    return 1\n", at + 1, "start b")
        cause = self.write("a.py", "def a():\n    return 2\n", at + 2, "change the total")
        control = self.write("b.py", "def b():\n    return 2\n", at + 3, "change b")
        fix = self.write("a.py", "def a():\n    return 3\n", at + 4, "Fix wrong total")
        found = cases.mine(self.repo, at - 10)["cases"]
        self.assertEqual([(c["introduced"], c["clean"], c["fix"]) for c in found], [(cause, control, fix)])
        self.assertFalse(found[0]["reviewed"])
        with self.assertRaises(ValueError):
            cases.pairs({"cases": found})
        found[0].update(reviewed=True)
        with self.assertRaises(ValueError):
            cases.pairs({"cases": found})
        found[0].update(expected=[{"path": "a.py", "category": "impact"}])
        self.assertEqual(cases.pairs({"cases": found})[0]["fix"], fix)

    @unittest.skipUnless(importlib.util.find_spec("tree_sitter"), "Install requirements/languages.txt")
    def test_services_count_feign_clients(self):
        for name, body in {
            "cart/src/main/java/Orders.java": '@FeignClient("orders")\ninterface Orders {\n'
            '  @GetMapping("/orders/{id}") String read(String id);\n}\n',
            "orders/src/main/java/Api.java": '@RestController\nclass Api {\n  @GetMapping("/orders/{id}")\n'
            "  String read(String id) { return id; }\n}\n",
        }.items():
            path = self.repo / name
            path.parent.mkdir(parents=True)
            path.write_text(body)
        commit(self.repo, 1_700_000_000)
        report = cases.services(self.repo, "orders|cart")
        self.assertEqual((report["expected"], report["matched"], report["extra"]), (1, 1, []))


if __name__ == "__main__":
    unittest.main()
