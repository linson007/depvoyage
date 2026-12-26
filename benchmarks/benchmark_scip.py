"""Build two disposable Maven projects and verify cross-JAR compiler lookups."""

import json
import os
import sqlite3
import subprocess
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, graph, scip_manifest

POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
 <modelVersion>4.0.0</modelVersion>
 <groupId>org.example</groupId><artifactId>{name}</artifactId><version>{version}</version>
 <properties><maven.compiler.release>17</maven.compiler.release></properties>
 {dependencies}
 <build><plugins><plugin><groupId>org.apache.maven.plugins</groupId>
 <artifactId>maven-compiler-plugin</artifactId><version>3.13.0</version></plugin></plugins></build>
</project>
"""
DEPENDENCY = """<dependencies><dependency><groupId>org.example</groupId>
 <artifactId>orders</artifactId><version>1.0</version></dependency></dependencies>"""
API = """package demo;
public class Api {
    public static final class Order {}
    public static Order buy() { return new Order(); }
}
"""
CLIENT = """package demo;
public class Client {
    public Api.Order run() {
        return Api.buy();
    }
}
"""
HANDLER = """package cart;
import demo.Api;
public class Handler {
    public Api.Order save() {
        return Api.buy();
    }
}
"""


def project(work, name):
    repo = work / name
    local = name == "orders"
    package = repo / "src/main/java" / ("demo" if local else "cart")
    package.mkdir(parents=True)
    if local:
        (package / "Api.java").write_text(API)
        (package / "Client.java").write_text(CLIENT)
    else:
        (package / "Handler.java").write_text(HANDLER)
    (repo / "pom.xml").write_text(
        POM.format(name=name, version="1.0" if local else "2.0", dependencies="" if local else DEPENDENCY)
    )
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "pom.xml", "src"], cwd=repo, check=True)
    subprocess.run(
        [
            "git",
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.org",
            "-c",
            "commit.gpgsign=false",
            "-c",
            "core.hooksPath=" + os.devnull,
            "commit",
            "-qm",
            "Synthetic compiler fixture",
        ],
        cwd=repo,
        check=True,
    )
    return subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip()


def verify(work, manifest):
    with closing(sqlite3.connect(":memory:")) as db:
        first = engine.index(db, work, True, code=True, scip_manifest=manifest)
        second = engine.index(db, work, True, code=True, scip_manifest=manifest)
        if first["errors"] or second["errors"] or second["scip"]["reused"] != 2:
            raise ValueError("Expected two reusable exports and complete Java syntax")
        symbols = [
            s
            for (s,) in db.execute(
                """SELECT symbol FROM occurrences WHERE path='orders/src/main/java/demo/Api.java'
             AND role='definition' AND line=4 AND symbol LIKE '%Api#buy().%'"""
            )
        ]
        if len(symbols) != 1:
            raise ValueError("Expected a single Maven definition for Api.buy")

        def callers():
            result = graph.run(db, "references", node="scip:" + symbols[0], kind="callers")
            if result["truncated"]:
                raise ValueError("Expected complete compiler callers")
            return sorted((hit["path"], hit["line"]) for hit in result["evidence"])

        expected = [("orders/src/main/java/demo/Client.java", 4), ("shop/src/main/java/cart/Handler.java", 5)]
        if callers() != expected:
            raise ValueError("Expected both local and cross-JAR callers")

        # A source-level DTO reference and an invocation are different forms of evidence.
        (dto,) = [
            symbol
            for (symbol,) in db.execute(
                """SELECT DISTINCT symbol FROM occurrences WHERE role='definition'
            AND path='orders/src/main/java/demo/Api.java' AND symbol LIKE '%Api#Order#'"""
            )
        ]
        alternate = dto.replace(" 1.0 ", " 1.1 ")

        def sites(symbol, versions="exact"):
            result = graph.run(db, "symbol_occurrences", symbol=symbol, versions=versions)
            if result["truncated"] or any(
                hit["symbol"] != dto or hit["exact"] != (dto == symbol) for hit in result["matches"]
            ):
                raise ValueError("Expected version-aware DTO references")
            return sorted((m["path"], m["line"], m["role"]) for m in result["matches"])

        direct = sites(dto)
        if ("shop/src/main/java/cart/Handler.java", 4, "reference") not in direct or (
            "orders/src/main/java/demo/Api.java",
            3,
            "definition",
        ) not in direct:
            raise ValueError("Expected the provider DTO and a consumer in a separate Maven repository")
        if sites(alternate) or sites(alternate, "all") != direct:
            raise ValueError("A different version must require explicit candidate lookup")
        graph.restrict(db, ["orders"])
        if callers() != expected[:1]:
            raise ValueError("Expected only the visible caller")
        scoped = [s for s in direct if s[0].startswith("orders/")]
        if sites(dto) != scoped or sites(alternate, "all") != scoped:
            raise ValueError("DTO matches must use the same folder grants as callers")
        return {
            "imports": first["scip"],
            "reused": second["scip"]["reused"],
            "callers": expected,
            "scoped_callers": 1,
            "dto_sites": direct,
            "scoped_dto_sites": len(scoped),
            "alternate_version_exact": 0,
            "alternate_version_candidates": len(direct),
        }


def benchmark():
    with TemporaryDirectory() as directory:
        root = Path(directory).resolve()
        work = root / "source"
        # Keep even the synthetic provider JAR outside the operator's Maven repository.
        options = [
            "--batch-mode",
            "--strict-checksums",
            "--no-transfer-progress",
            "-Dmaven.repo.local=" + str(root / "m2"),
            "-DskipTests",
        ]
        exports = []
        for name in ("orders", "shop"):
            sha = project(work, name)
            path = root / (name + ".scip")
            if name == "orders":
                subprocess.run(
                    ["mvn", *options, "clean", "install"],
                    cwd=work / name,
                    check=True,
                    stdout=subprocess.DEVNULL,
                )
            subprocess.run(
                [
                    "scip-java",
                    "index",
                    "--build-tool",
                    "maven",
                    "--output",
                    str(path),
                    "--",
                    *options,
                    "clean",
                    "verify",
                ],
                cwd=work / name,
                check=True,
                stdout=subprocess.DEVNULL,
            )
            exports.append((name, sha, path.name))
        manifest = root / "exports.json"
        manifest.write_text(json.dumps(scip_manifest.bundle(root, exports)))
        return verify(work, manifest)


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
