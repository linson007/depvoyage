"""Shared fixture data and optional integration capabilities."""

import importlib.util
import shutil
from pathlib import Path

from depvoyage import semantic, ts_analysis

INSTALLED = (
    shutil.which("node")
    and (ts_analysis.SCRIPT.parent / "node_modules/typescript").exists()
    and importlib.util.find_spec("tree_sitter_typescript")
)

AVAILABLE = all(importlib.util.find_spec(name) for name in ("numpy", "onnxruntime", "tokenizers")) and all(
    (semantic.DIRECTORY / Path(name).name).is_file() for name in semantic.FILES
)


TRACE = "a" * 32
SPAN = "1" * 16
CHILD = "2" * 16
BASE = dict(
    kind="span", trace=TRACE, span=SPAN, at=100 * 10**9, environment="prod", service="orders", error=True
)
WMS = dict(
    BASE, parent=SPAN, span=CHILD, service="warehouse", url="https://wms.example/release", at=101 * 10**9
)
SIGNAL = dict(kind="log", environment="prod", service="warehouse", at=102 * 10**9, signal="timeout")


def export(timestamp, env="prod"):
    def attr(key, value):
        return {"key": key, "value": {"stringValue": value}}

    span = {
        "startTimeUnixNano": str(timestamp * 10**9),
        "kind": 3,
        "attributes": [attr("url.full", "https://wms.example/release?token=secret")],
    }
    attrs = [attr("service.name", "warehouse")]
    if env:
        attrs.append(attr("deployment.environment.name", env))
    return {"resourceSpans": [{"resource": {"attributes": attrs}, "scopeSpans": [{"spans": [span]}]}]}


def comparable(value):
    """Two independent queries share all evidence and pins but run at different times."""
    if isinstance(value, list):
        return [comparable(v) for v in value]
    if not isinstance(value, dict):
        return value
    row = {k: comparable(v) for k, v in value.items()}
    if "snapshot_info" in row:
        from datetime import datetime

        assert datetime.fromisoformat(row["snapshot_info"].pop("analyzed_at")).tzinfo
    return row
