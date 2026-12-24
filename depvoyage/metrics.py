"""Prometheus text metrics with bounded labels. Never expose paths, services or callers."""

import json
import sqlite3
import threading
import time
from collections import Counter
from contextlib import closing
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUCKETS = (0.01, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20)
_lock = threading.Lock()
_requests: dict = Counter()
_durations: dict = {}


def record(tool, outcome, elapsed):
    with _lock:
        _requests[tool or "none", outcome] += 1
        row = _durations.setdefault(tool or "none", [0] * (len(BUCKETS) + 1) + [0.0])
        row[next((i for i, bound in enumerate(BUCKETS) if elapsed <= bound), len(BUCKETS))] += 1
        row[-1] += elapsed


def snapshot(path):
    """Read index health without failing a scrape while the graph is replaced."""
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=1)) as db:
            metadata = dict(
                db.execute(
                    "SELECT key,value FROM metadata WHERE key IN ('refreshed_at','hub_pending','hub_rejected','hub_synced_at')"
                )
            )
            files, errors = db.execute("SELECT count(*),count(error) FROM files").fetchone()
        age = time.time() - datetime.fromisoformat(metadata["refreshed_at"]).timestamp()
        yield "depvoyage_index_up", 1
        yield "depvoyage_index_age_seconds", round(max(0, age), 1)
        if synced := metadata.get("hub_synced_at"):
            sync_age = time.time() - datetime.fromisoformat(synced).timestamp()
            yield "depvoyage_hub_sync_age_seconds", round(max(0, sync_age), 1)
        yield "depvoyage_index_files", files
        yield "depvoyage_index_parse_errors", errors
        yield "depvoyage_repositories_pending", len(json.loads(metadata.get("hub_pending", "{}")))
        yield "depvoyage_repositories_rejected", len(json.loads(metadata.get("hub_rejected", "{}")))
    except (sqlite3.Error, KeyError, ValueError):
        yield "depvoyage_index_up", 0


def render(path):
    lines = ["# TYPE depvoyage_requests_total counter"]
    with _lock:
        for (tool, outcome), count in sorted(_requests.items()):
            lines.append(f'depvoyage_requests_total{{tool="{tool}",outcome="{outcome}"}} {count}')
        lines.append("# TYPE depvoyage_request_seconds histogram")
        for tool, row in sorted(_durations.items()):
            total = 0
            for bound, count in zip([*BUCKETS, "+Inf"], row):
                total += count
                lines.append(f'depvoyage_request_seconds_bucket{{tool="{tool}",le="{bound}"}} {total}')
            lines.append(f'depvoyage_request_seconds_sum{{tool="{tool}"}} {row[-1]:.6f}')
            lines.append(f'depvoyage_request_seconds_count{{tool="{tool}"}} {total}')
    for name, value in snapshot(path):
        lines += [f"# TYPE {name} gauge", f"{name} {value}"]
    return "\n".join(lines) + "\n"


def serve(path, port, host="127.0.0.1"):
    """Use a separate port so a public proxy never exposes operational data."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = render(path).encode() if self.path == "/metrics" else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Type", "text/plain; version=0.0.4")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
