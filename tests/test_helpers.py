"""Local URL helpers: follow the simple ones, and stay silent about the rest."""

import importlib.util
import sqlite3
import tempfile
import unittest
from pathlib import Path

from depvoyage import engine


@unittest.skipUnless(importlib.util.find_spec("tree_sitter"), "Install requirements/languages.txt")
class Helpers(unittest.TestCase):
    def client(self, name, source):
        """Return the outgoing URLs recorded for one file."""
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder, "shop")
            root.mkdir()
            (root / name).write_text(source)
            db = sqlite3.connect(":memory:")
            try:
                engine.index(db, root)
                return {r[0] for r in db.execute("SELECT dst FROM edges WHERE rel LIKE 'calls_%'")}
            finally:
                db.close()

    def java(self, helper, call='url("orders")', extra=""):
        return self.client(
            "Client.java",
            "class Client {\n  RestTemplate restTemplate;\n"
            f"  {helper}\n  {extra}\n"
            f'  void load() {{ String base = {call}; restTemplate.getForObject(base + "/v1/items", String.class); }}\n'
            "}\n",
        )

    def test_java_helper_with_one_return(self):
        body = 'String url(String name) { return "http://" + name; }'
        for modifier in ("private", "private static", "final"):
            self.assertTrue(
                any("http://orders/v1/items" in u for u in self.java(f"{modifier} {body}")), modifier
            )
        self.assertTrue(
            any("http://orders/" in u for u in self.java("private " + body, 'this.url("orders")'))
        )

    def test_java_alternative_destinations(self):
        start = """class Routing {
          RestTemplate restTemplate;
          private String url(String service) {return "http://" + service;}
          void send(boolean priority) {
            String normal = url("normal");
            String fast = url("fast");
            String target = "http://unused/api";
        """
        choice = 'if (priority) {target = fast + "/rush";} else {target = normal + "/orders";}'
        call = "restTemplate.exchange(target, HttpMethod.POST, req, String.class);"

        def targets(body):
            return self.client("Routing.java", start + body + "}}")

        expected = {"url:http://normal/orders", "url:http://fast/rush"}
        self.assertEqual(targets(choice + call), expected)
        ternary = 'priority ? fast + "/rush" : normal + "/orders"'
        self.assertEqual(targets(call.replace("target", ternary)), expected)
        self.assertEqual(targets("String site = " + ternary + ";" + call.replace("target", "site")), expected)
        for body in (
            choice.partition(" else")[0] + call,
            choice.replace("normal", "unknown") + call,
            choice.replace("target = normal", "other = normal") + call,
            choice + 'target = "http://elsewhere";' + call,
            "while (valid) {" + choice + "}" + call,
            call + choice,
            choice.replace("target = fast", "target += fast") + call,
        ):
            self.assertFalse(any(t.startswith("url:") for t in targets(body)), body)

    def test_single_private_url_argument(self):
        def analyze(access="private", more="", before="", receiver="", base='"http://orders"'):
            return self.client(
                "Client.java",
                f"""class Client {{
                RestTemplate client;
                void run() {{String base = {base}; {receiver}load(base, 1); {more}}}
                {access} void load(String url, int id) {{
                    {before}
                    client.getForObject(url + "/items", String.class);
                }}
            }}""",
            )

        self.assertEqual(analyze(receiver="this."), {"url:http://orders/items"})
        for options in (
            {"receiver": "other."},
            {"access": "public"},
            {"more": 'load("http://else",2);'},
            {"before": "url = update();"},
            {"base": '"https://user:pass@host"'},
        ):
            self.assertFalse(any(t.startswith("url:") for t in analyze(**options)), options)

    def test_java_helpers_that_stay_unknown(self):
        body = 'String url(String name) { return "http://" + name; }'
        unsafe = {
            "a subclass could replace it": body,
            "two returns": 'private String url(String n) { if (n == null) return "http://a"; return "http://" + n; }',
            "parameter is reassigned": 'private String url(String n) { n = "other"; return "http://" + n; }',
            "recursion": "private String url(String n) { return url(n) + n; }",
        }
        for reason, helper in unsafe.items():
            self.assertFalse(any("http://" in u for u in self.java(helper)), reason)
        overload = 'private String url(int port) { return "http://b"; }'
        self.assertFalse(any("http://" in u for u in self.java("private " + body, extra=overload)))
        self.assertFalse(any("http://" in u for u in self.java("private " + body, 'other.url("orders")')))

    def test_two_calls_do_not_share_an_argument(self):
        found = self.client(
            "Client.java",
            "class Client {\n  RestTemplate restTemplate;\n"
            '  private String url(String name) { return "http://" + name; }\n'
            '  void a() { restTemplate.getForObject(url("orders") + "/a", String.class); }\n'
            '  void b() { restTemplate.getForObject(url("stock") + "/b", String.class); }\n}\n',
        )
        self.assertEqual({u[u.index("http") :] for u in found}, {"http://orders/a", "http://stock/b"})

    def test_typescript_and_go_helpers(self):
        for helper in (
            "const url = (name: string) => `http://${name}`;",
            "function url(name: string) { return `http://${name}`; }",
        ):
            found = self.client(
                "a.ts", helper + '\nexport function load() { return fetch(url("orders") + "/a"); }\n'
            )
            self.assertTrue(any("http://orders/a" in u for u in found), helper)
        shadowed = "export function load(url: any) { return fetch(url('orders') + '/a'); }\n"
        found = self.client("a.ts", "const url = (name: string) => `http://${name}`;\n" + shadowed)
        self.assertFalse(any("http://" in u for u in found))
        found = self.client(
            "a.go",
            'package a\nimport "net/http"\n'
            'func url(name string) string { return "http://" + name }\n'
            'func Load() { http.Get(url("orders") + "/a") }\n',
        )
        self.assertTrue(any("http://orders/a" in u for u in found))


if __name__ == "__main__":
    unittest.main()
