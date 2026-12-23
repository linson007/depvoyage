"""Measure repeated route collisions and ambiguous imports on generated checkouts."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine


def run(size=100):
    with TemporaryDirectory() as tmp, closing(sqlite3.connect(":memory:")) as db:
        root = Path(tmp).resolve()
        for i in range(size):
            service = root / f"service{i}"
            (service / "pkg").mkdir(parents=True)
            (service / "api.py").write_text('@app.get("/shared")\ndef route(): pass')
            (service / "pkg/common.py").write_text("def process(): pass")
            client = root / f"client{i}"
            client.mkdir()
            (client / "use.py").write_text(
                "from pkg.common import process\n"
                f'def send(): requests.get("https://service{i}/shared")\n'
                f'def unknown(): requests.get("https://missing{i}/shared")\n'
                "def ambiguous(): process()"
            )
        if engine.index(db, root)["errors"]:
            raise ValueError("Unexpected parse failure")
        actual = set(
            db.execute("""SELECT c.path,h.path FROM edges c JOIN edges h ON c.dst=h.src
            WHERE c.rel='http_client' AND h.rel='http_handler'""")
        )
        expected = {(f"client{i}/use.py", f"service{i}/api.py") for i in range(size)}
        unknown = db.execute(
            "SELECT count(*) FROM edges WHERE rel='http_client' AND src LIKE '%.unknown'"
        ).fetchone()[0]
        imports = db.execute("""SELECT count(DISTINCT r.path) FROM bindings r JOIN bindings d USING(symbol)
            WHERE r.role='py_calls' AND d.role IN ('definition','package_definition','alias_definition')""").fetchone()[
            0
        ]
        return dict(
            services=size,
            recovered=len(expected & actual),
            wrong_pairs=len(actual - expected),
            unknown_host_links=unknown,
            ambiguous_import_links=imports,
        )


if __name__ == "__main__":
    report = run()
    print(json.dumps(report))
    if report["recovered"] != report["services"] or any(
        report[key] for key in ("wrong_pairs", "unknown_host_links", "ambiguous_import_links")
    ):
        raise SystemExit(1)
