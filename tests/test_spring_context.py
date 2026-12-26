"""Remote Spring context path inference must remain cited and independently scoped."""

import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from depvoyage import context, engine, graph, publish_index, review
from tests.test_service_links import installed
from tests.test_hub import commit


CONFIG = "settings/src/main/resources/shared/accounts.yml"
APP = "accounts/src/main/resources/bootstrap.yml"
SERVER = "accounts/src/main/java/Users.java"
CLIENT = "cart/src/main/java/Accounts.java"
CALLER = "java:" + CLIENT + ".save"
HANDLER = "java:" + SERVER + ".Users.save"


@unittest.skipUnless(installed("tree_sitter", "tree_sitter_java", "yaml"), "Java and YAML")
class SpringContext(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.write(APP, "spring.application.name: accounts")
        self.write(
            SERVER,
            """@RequestMapping("/users") class Users {
          @RequestMapping(method=RequestMethod.POST) void save(){}
          @GetMapping("/{id}") void read(){}
          @PostMapping(path=UNKNOWN) void unknown(){}
        }""",
        )
        self.write(
            CLIENT,
            """@FeignClient(name="accounts") interface Accounts {
          @RequestMapping(value="/api/users",method=RequestMethod.POST) void save();
          @GetMapping("/api/users/{user}") String read();
          @PostMapping("/users") void wrong();
        }""",
        )
        self.config = self.write(
            CONFIG, "server:\n  servlet:\n    context-path: /api\nother: private-value\n"
        )

    def write(self, path, data):
        out = self.root / path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(data)
        return out

    def path(self, db=None, start=CALLER, end=HANDLER):
        return graph.run(db or self.db, "find_path", node=start, end=end, direction="forward")

    def locate(self, db=None):
        return graph.run(db or self.db, "locate_code", query="POST /api/users", kind="implementations")

    def test_method_only_and_template(self):
        self.assertFalse(engine.index(self.db, self.root, code=True)["errors"])
        chain = self.path()
        self.assertTrue(chain["path_found"])
        self.assertEqual([e["path"] for e in chain["evidence"]], [CLIENT, SERVER])
        proof = chain["evidence"][-1]["configuration"]
        self.assertEqual({(p["path"], p["line"]) for p in proof}, {(APP, 1), (CONFIG, 3)})
        for p in proof:
            self.assertNotIn("private-value", str(graph.run(self.db, "get_evidence", **p)))
        self.assertTrue(
            self.path(start=CALLER.replace(".save", ".read"), end=HANDLER.replace(".save", ".read"))[
                "path_found"
            ]
        )
        self.assertFalse(self.path(start=CALLER.replace(".save", ".wrong"))["path_found"])
        self.assertFalse(self.path(end=HANDLER.replace(".save", ".unknown"))["path_found"])
        self.assertEqual([r["path"] for r in self.locate()["matches"]], [SERVER])
        self.assertEqual(self.locate()["matches"][0]["evidence"][0]["configuration"], proof)
        self.assertFalse(
            graph.run(self.db, "search_code", query="private-value", strategy="literal")["matches"]
        )
        for path in (CONFIG, SERVER):
            impact = graph.run(self.db, "impact_summary", path=path)
            self.assertIn("cart", {r["service"] for r in impact["groups"]})

    def test_visibility(self):
        engine.index(self.db, self.root)
        removed = dict(category="removed_route", target="route:POST /api/users", relation="handles")
        head = context.review_neighbors(self.db, removed)
        self.assertEqual({r["path"] for r in head["locations"]}, {SERVER, CLIENT})
        for grant in (
            ["accounts", "cart"],
            ["accounts/src/main/java", "settings", "cart"],
            ["cart", "settings"],
            ["accounts", "settings"],
            ["settings"],
        ):
            with self.subTest(grant=grant), closing(sqlite3.connect(":memory:")) as scoped:
                self.db.backup(scoped)
                graph.restrict(scoped, grant)
                self.assertFalse(self.path(scoped)["path_found"])
                self.assertEqual(bool(self.locate(scoped)["matches"]), grant == ["accounts", "settings"])
                if "settings" not in grant:
                    self.assertNotIn(CONFIG, str(graph.run(scoped, "references", node=HANDLER)))
                    self.assertNotIn(SERVER, str(context.review_neighbors(scoped, removed)))
                if "accounts" not in grant:
                    self.assertNotIn(APP, str(self.locate(scoped)))
        graph.restrict(self.db, ["accounts", "cart", "settings"])
        self.assertTrue(self.path()["path_found"])

    def test_rest_client_uses_effective_path_and_scope(self):
        path = "mobile/src/main/java/Rest.java"
        self.write(
            path,
            """class Rest {
            RestTemplate client;
            void read() { client.getForObject("http://accounts/api/users/7", String.class); }
            void wrong() { client.getForObject("http://accounts/users/7", String.class); }
        }""",
        )
        engine.index(self.db, self.root)
        end = HANDLER.replace(".save", ".read")

        def read(name):
            return self.path(start="java:" + path + ".Rest." + name, end=end)

        self.assertTrue(read("read")["path_found"])
        self.assertFalse(read("wrong")["path_found"])
        graph.restrict(self.db, ["accounts", "mobile"])
        self.assertFalse(read("read")["path_found"])

    def test_configured_feign_webclient_and_rest(self):
        settings = "buyer/src/main/resources/application.yml"
        config = self.write(settings, "spring.application.name: buyer\naccounts.url: http://accounts/api\n")
        path = "buyer/src/main/java/Clients.java"
        self.write(
            path,
            """@FeignClient(name="fallback", url="${accounts.url}", path="/users")
            interface UsersClient {
                @PostMapping void create();
                @GetMapping("/{id}") String get();
            }
            class Clients {
                WebClient.Builder builder;
                WebClient web;
                RestTemplate rest;
                @Value("${accounts.url}") String base;
                void submit(){ builder.build().post().uri(base + "/users"); }
                void send(){ builder.baseUrl(base).build().post().uri("/users"); }
                void invoke(){ web.post().uri(base + "/users"); }
                void use(){ WebClient.create(base).post().uri("/users"); }
                void call(){ rest.postForObject(base + "/users", null, String.class); }
                void shadow(String base){ web.post().uri(base + "/users"); }
                void unrelated(Other other){ other.post().uri(base + "/users"); }
            }""",
        )

        def start(method):
            return "java:" + path + "." + method

        def target(method, db=None):
            return self.path(db, start(method))

        self.assertFalse(engine.index(self.db, self.root)["errors"])
        for name in (
            "create",
            "Clients.submit",
            "Clients.send",
            "Clients.invoke",
            "Clients.use",
            "Clients.call",
        ):
            chain = target(name)
            self.assertTrue(chain["path_found"], (name, chain))
            sites = chain["evidence"][0]["configuration"]
            self.assertIn((settings, 2), [(s["path"], s["line"]) for s in sites])
        for name in ("Clients.shadow", "Clients.unrelated"):
            self.assertFalse(target(name)["path_found"], name)
        for grant in (["buyer/src/main/java", "settings", "accounts"], ["buyer/src/main/java"]):
            with closing(sqlite3.connect(":memory:")) as scoped:
                self.db.backup(scoped)
                graph.restrict(scoped, grant)
                self.assertFalse(target("create", scoped)["path_found"])
                answer = graph.run(scoped, "locate_code", query="POST /api/users")
                self.assertNotIn(path, str(answer))
                self.assertEqual(bool(answer["matches"]), "accounts" in grant)
                self.assertNotIn(settings, str(answer))
        settings2 = self.write(
            "buyer/src/main/resources/application.properties", "accounts.url=http://other/api"
        )
        engine.index(self.db, self.root)
        self.assertFalse(target("create")["path_found"])
        settings2.unlink()
        config.write_text("spring.application.name: buyer\naccounts.url: http://missing/elsewhere\n")
        engine.index(self.db, self.root)
        self.assertFalse(target("create")["path_found"])
        observed = graph.run(self.db, "reconcile", node="service:buyer")
        self.assertTrue(
            any(
                p["interface"] == "http:missing/elsewhere/users" and p["signals"] == ["static"]
                for p in observed["pairs"]
            )
        )
        result = graph.run(self.db, "locate_code", query="POST /elsewhere/users")
        self.assertIn("no_visible_handler", result["gaps"])
        self.assertEqual([r["path"] for r in result["matches"]], [path])
        config.unlink()
        engine.index(self.db, self.root)
        self.assertFalse(graph.run(self.db, "locate_code", query="POST /elsewhere/users")["matches"])

    def test_explicit_feign_url_beats_name_and_strips_query(self):
        file = self.write(
            CLIENT,
            """@FeignClient(name="other",url="http://accounts/api")
             interface Accounts { @PostMapping("/users") void save(); }""",
        )
        engine.index(self.db, self.root)
        self.assertTrue(self.path()["path_found"])
        file.write_text(file.read_text().replace("http://accounts/api", "http://user:pass@accounts/api"))
        engine.index(self.db, self.root)
        self.assertFalse(self.path()["path_found"])

    def test_ambiguous_changes_deletion_and_fresh_parity(self):
        engine.index(self.db, self.root)
        duplicate = self.write(
            "other/src/main/resources/shared/accounts.yaml", "server.servlet.context-path: /other"
        )
        local = self.write(
            "accounts/src/main/resources/application.properties", "server.servlet.context-path=/else"
        )
        for conflict in (duplicate, local):
            self.assertFalse(engine.index(self.db, self.root)["errors"])
            self.assertFalse(self.path()["path_found"])
            conflict.unlink()
        self.assertEqual(engine.index(self.db, self.root)["removed"], 1)
        self.assertTrue(self.path()["path_found"])
        self.config.write_text("server.servlet.context-path: /v2")
        self.assertEqual(engine.index(self.db, self.root)["reindexed"], 1)
        self.assertFalse(self.path()["path_found"])
        self.assertFalse(self.locate()["matches"])
        self.config.unlink()
        self.assertEqual(engine.index(self.db, self.root)["removed"], 1)
        self.assertTrue(self.path(start=CALLER.replace(".save", ".wrong"))["path_found"])
        with closing(sqlite3.connect(":memory:")) as fresh:
            engine.index(fresh, self.root)
            for table in ("edges", "bindings", "words", "excerpts", "concepts"):
                self.assertEqual(
                    sorted(self.db.execute("SELECT * FROM " + table)),
                    sorted(fresh.execute("SELECT * FROM " + table)),
                    table,
                )

    def test_profiles_and_ambiguous_name(self):
        self.config.write_text(
            "server.servlet.context-path: /old\n---\nspring.config.activate.on-profile: qa\nserver.servlet.context-path: /api"
        )
        engine.index(self.db, self.root)
        self.assertFalse(self.path()["path_found"])
        engine.index(self.db, self.root, profile="qa")
        self.assertTrue(self.path()["path_found"])
        override = self.write(
            "settings/src/main/resources/shared/accounts-qa.properties", "server.servlet.context-path=/new"
        )
        engine.index(self.db, self.root, profile="qa")
        self.assertFalse(self.path()["path_found"])
        override.write_text("server.servlet.context-path=${UNRESOLVED}")
        engine.index(self.db, self.root, profile="qa")
        self.assertFalse(self.path()["path_found"])
        override.unlink()
        self.write("another/src/main/resources/application.yml", "spring.application.name: accounts")
        engine.index(self.db, self.root, profile="qa")
        self.assertFalse(self.path()["path_found"])

    def test_git_replica_and_review(self):
        for name in ("cart", "accounts", "settings"):
            commit(self.root / name, 1700000000)
        with closing(sqlite3.connect(self.root / "shard.sqlite")) as db:
            engine.index(db, self.root, True)
        publish_index.publish(self.root / "out.sqlite", [self.root / "shard.sqlite"])
        with closing(sqlite3.connect(self.root / "out.sqlite")) as replica:
            self.assertTrue(self.path(replica)["path_found"])
            graph.restrict(replica, ["accounts", "cart"])
            self.assertFalse(self.path(replica)["path_found"])
        self.config.write_text("server.servlet.context-path: /new")
        commit(self.root / "settings", 1700000010)
        engine.index(self.db, self.root, True)
        with closing(sqlite3.connect(self.root / "shard.sqlite")) as original:
            result = review.compare(original, self.db)
            self.assertIn(
                ("removed_context_path", CONFIG), {(r["category"], r["path"]) for r in result["candidates"]}
            )
