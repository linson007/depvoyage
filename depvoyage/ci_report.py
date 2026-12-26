"""Count-only CI output. Never render indexed strings into a job log or XML."""

from __future__ import annotations

from typing import Any
from xml.etree import ElementTree as ET


def path_summary(report: dict[str, Any]) -> str:
    coverage = report.get("path_coverage")
    if coverage is None:
        return "Git path coverage unverified. Compare the original diff with the indexed changes."
    noun = "path" if coverage["git"] == 1 else "paths"
    return f"{coverage['git']} Git {noun} changed · {coverage['reviewed']} reviewed · {coverage['omitted']} omitted."


DEFAULT = ("coverage", "changes", "graph", "owners")
OPTIONS = (*DEFAULT, "unresolved", "compiler")


def checks(report: dict[str, Any]) -> list[tuple[str, int, str]]:
    """Only operator-selected checks affect the gate and count-only JUnit failures."""
    rules = {
        "coverage": (
            "Traversal and snapshot",
            len(report["incomplete"]),
            "Check omitted paths, missing contracts and graph freshness.",
        ),
        "changes": (
            "Changed files",
            len(report["changed_parse_errors"]),
            "Fix parse errors in the proposed changes.",
        ),
        "graph": (
            "Visible graph",
            report["graph_parse_errors"],
            "Inspect parse failures that could hide consumers.",
        ),
        "owners": ("Service ownership", len(report["unowned"]), "Assign owners to affected services."),
        "unresolved": (
            "Unresolved calls",
            report.get("unresolved_calls", 0),
            "Verify dynamic and external call targets.",
        ),
        "compiler": (
            "Compiler gaps",
            report.get("compiler_gaps", 0),
            "Check compiler inputs and missing symbols.",
        ),
    }
    selected = report.get("gate_checks", DEFAULT)
    if not selected or any(name not in rules for name in selected):
        raise ValueError("Select one or more known gate checks.")
    return [rules[key] for key in dict.fromkeys(selected)]


def held(report: dict[str, Any]) -> bool:
    return any(count for _, count, _ in checks(report))


def summary(report: dict[str, Any]) -> str:
    outcome = "Review required" if held(report) else "No gate flags"
    lines = [
        f"## DepVoyage · {outcome}",
        "",
        path_summary(report),
        f"{report['changed_files']} indexed changes · {len(report['services'])} candidate services · {len(report['teams'])} known teams",
        "",
        "| Check | Flags | Follow-up |",
        "| --- | ---: | --- |",
    ]
    for name, count, hint in checks(report):
        lines.append(f"| {name} | {count} | {hint if count else '—'} |")
    if "gate_checks" in report:
        omitted = [name for name in OPTIONS if name not in report["gate_checks"]]
        lines.append("\nOutside the selected gate · " + (", ".join(omitted) or "none"))
    label = "Visible graph" if "gate_checks" in report else "Advisory"
    lines.extend(
        [
            "",
            f"{label} · {report['unresolved_calls']} unresolved calls · {report['compiler_gaps']} compiler gaps.",
            "Counts cover visible evidence only. Inspect the private report and run the relevant tests before merging.",
            "",
        ]
    )
    return "\n".join(lines)


def junit(report: dict[str, Any]) -> str:
    cases = checks(report)
    root = ET.Element(
        "testsuite",
        name="DepVoyage",
        tests=str(len(cases)),
        errors="0",
        failures=str(sum(bool(count) for _, count, _ in cases)),
    )
    for name, count, hint in cases:
        item = ET.SubElement(root, "testcase", classname="DepVoyage.review", name=name)
        if count:
            ET.SubElement(item, "failure", message=f"{count} review flags", type="ReviewRequired").text = hint
    ET.SubElement(root, "system-out").text = path_summary(report)
    return ET.tostring(root, encoding="unicode") + "\n"
