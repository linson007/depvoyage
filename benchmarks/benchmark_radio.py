"""Offline synthetic radio network replay. Fixture sources are never executed."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from depvoyage import engine, graph

INITIAL = {
    "studio/live.py": '''def transmit():
    broker.publish({}, topic="radio.live")

def rehearsal():
    broker.publish({}, topic="radio.live.test")

def silence():
    broker.publish({}, topic="radio.offline")

def relay(channel):
    broker.publish({}, topic=channel)
''',
    "archive/tape.py": '''@broker.subscriber("radio.live")
def record():
    pass

@broker.subscriber("radio.live.test")
def preview():
    pass
''',
    "display/sign.py": '''@broker.subscriber("radio.live")
def announce():
    pass
''',
    "metrics/count.py": '''@broker.subscriber("radio.live.v2")
def tally():
    pass
''',
}

# The archive stays on v1. Metrics was provisioned ahead of the cutover.
CUTOVER = {
    "studio/live.py": INITIAL["studio/live.py"].replace('"radio.live"', '"radio.live.v2"'),
    "display/sign.py": '''@broker.subscriber("radio.live.v2")
def announce():
    pass
''',
}

# Hand-labeled publisher -> subscriber sets, independent of topic parsing.
LIVE = "python:studio/live.py.transmit"
TEST = "python:studio/live.py.rehearsal"
OFF = "python:studio/live.py.silence"
RELAY = "python:studio/live.py.relay"
BEFORE = {
    LIVE: ("python:archive/tape.py.record", "python:display/sign.py.announce"),
    TEST: ("python:archive/tape.py.preview",),
    OFF: (),
}
AFTER = {
    LIVE: ("python:display/sign.py.announce", "python:metrics/count.py.tally"),
    TEST: ("python:archive/tape.py.preview",),
    OFF: (),
}


def write_snapshot(root, files):
    for name, source in files.items():
        path = root / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(source, encoding="utf-8")


def measure(db, root, labels):
    index = engine.index(db, root)
    if index["errors"]:
        raise ValueError(index["errors"])
    actual = set()
    unsupported = {}
    for caller in (*labels, RELAY):
        result = graph.run(db, "expand_node", node=caller, direction="forward", depth=4)
        if result["truncated"] or result["parse_errors"]:
            raise ValueError(f"Incomplete traversal for {caller}")
        edges = result["evidence"]
        handlers = {edge["source"] for edge in edges if edge["relation"] == "consumes"}
        if caller == RELAY:
            unsupported[caller] = {"reason": "runtime topic", "observed": sorted(handlers)}
            continue
        if not any(e["source"] == caller and e["relation"] == "publishes" for e in edges):
            raise ValueError(f"Missing publisher evidence for {caller}")
        actual.update((caller, handler) for handler in handlers)

    expected = {(caller, handler) for caller, handlers in labels.items() for handler in handlers}
    return {
        "reindexed": index["reindexed"],
        "scored_callers": len(labels),
        "unsupported": unsupported,
        "recovered": sorted(actual & expected),
        "missing": sorted(expected - actual),
        "unexpected": sorted(actual - expected),
    }


def replay():
    with TemporaryDirectory() as directory, closing(sqlite3.connect(":memory:")) as db:
        root = Path(directory)
        write_snapshot(root, INITIAL)
        before = measure(db, root, BEFORE)
        write_snapshot(root, CUTOVER)
        after = measure(db, root, AFTER)
        with closing(sqlite3.connect(":memory:")) as clean:
            fresh = measure(clean, root, AFTER)
        parity = all(after[k] == fresh[k] for k in after if k != "reindexed")
        return {
            "before": before,
            "after": after,
            "fresh": fresh,
            "clean_parity": parity,
            "passed": parity and all(
                not r["missing"] and not r["unexpected"] for r in (before, after, fresh)
            ),
        }


if __name__ == "__main__":
    report = replay()
    print(json.dumps(report, indent=2, sort_keys=True))
    raise SystemExit(0 if report["passed"] else 1)
