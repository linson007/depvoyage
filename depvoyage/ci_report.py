"""Count-only CI output. Never render indexed strings into a job log or XML."""

from xml.etree import ElementTree as ET


def path_summary(report):
    coverage = report.get("path_coverage")
    if coverage is None:
        return "Git path coverage unverified. Compare the original diff with the indexed changes."
    noun = "path" if coverage["git"] == 1 else "paths"
    return f"{coverage['git']} Git {noun} changed · {coverage['reviewed']} reviewed · {coverage['omitted']} omitted."


def checks(report):
    """These four checks are also the exit criteria for depvoyage-pr --gate."""
    return [
        (
            "Traversal and snapshot",
            len(report["incomplete"]),
            "Check omitted paths, missing contracts and graph freshness.",
        ),
        ("Changed files", len(report["changed_parse_errors"]), "Fix parse errors in the proposed changes."),
        ("Visible graph", report["graph_parse_errors"], "Inspect parse failures that could hide consumers."),
        ("Service ownership", len(report["unowned"]), "Assign owners to affected services."),
    ]


def held(report):
    return any(count for _, count, _ in checks(report))


def summary(report):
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
    lines.extend(
        [
            "",
            f"Advisory · {report['unresolved_calls']} unresolved calls · {report['compiler_gaps']} compiler gaps.",
            "Counts cover visible evidence only. Inspect the private report and run the relevant tests before merging.",
            "",
        ]
    )
    return "\n".join(lines)


def junit(report):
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
