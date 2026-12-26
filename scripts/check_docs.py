"""Check local Markdown links, evidence examples and the documented MCP registry."""

import json
import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from depvoyage import engine, graph


def check_tool_inputs(readme, tools):
    """Check the Inputs column independently of examples in the Result column."""
    rows = dict(re.findall(r"^\| `([a-z_]+)` \| ([^|\n]*)\|", readme, re.M))
    names = {tool["name"] for tool in tools}
    if names != rows.keys():
        yield f"README tool differences: {sorted(names ^ rows.keys())}"
    for tool in tools:
        name = tool["name"]
        if name in rows:
            missing = set(tool["inputSchema"]["properties"]) - set(re.findall(r"\w+", rows[name]))
            if missing:
                yield f"README inputs missing for {name}: {sorted(missing)}"


def check_shadow():
    results = json.loads(Path("benchmarks/spring_shadow_results.json").read_text())
    conditions = {
        condition["first_lookup"]: {row["system"]: row for row in condition["summary"]}
        for condition in results["conditions"]
    }
    doc = Path("architecture/SHADOW.md").read_text()
    names = {
        "combined": "Native + both",
        "native": "Native graph",
        "native+graphify": "Native + Graphify",
        "native+repowise": "Native + Repowise",
        "bm25": "BM25",
    }
    for system in conditions[True]:
        name = names.get(system, system.capitalize())
        rows = [conditions[choice][system] for choice in (False, True)]
        scores = [f"{round(row['success'] * row['count'])}/{row['count']}" for row in rows]
        expected = f"| {name} | {scores[0]} | {scores[1]} | {rows[1]['tokens']:,.0f} |"
        if expected not in doc.splitlines():
            yield f"Refresh the {name} row in architecture/SHADOW.md"


def check():
    errors = []
    count = 0
    files = subprocess.check_output(["git", "ls-files", "-z", "*.md"], text=True)
    architecture = Path("architecture/README.md")
    guides = {
        Path(filename) for filename in files.split("\0")
        if Path(filename).parent == architecture.parent and Path(filename) != architecture
    }
    for filename in filter(None, files.split("\0")):
        path = Path(filename)
        # A deleted guide remains in the index until its removal is staged.
        if not path.exists():
            continue
        body = re.sub(r"^```.*?^```", "", path.read_text(), flags=re.M | re.S)
        if body.count("<details>") != body.count("</details>"):
            errors.append(f"{path} has unbalanced details tags")
        body = re.sub(r"`[^`\n]+`", "", body)
        for url in re.findall(r"\]\(([^)]+)\)", body):
            link = urlsplit(url)
            if link.scheme or link.netloc:
                continue
            target = path.parent / unquote(link.path) if link.path else path
            if path == architecture and link.path:
                guides.discard(target)
            count += 1
            if not target.exists():
                errors.append(f"{path} links to missing {url}")
            elif link.fragment and target.suffix == ".md":
                headings = re.findall(r"^#{1,6} (.+)$", target.read_text(), re.M)
                anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                if unquote(link.fragment) not in anchors:
                    errors.append(f"{path} links to missing heading {url}")
            elif link.fragment.startswith("L") and target.is_file():
                lines = re.fullmatch(r"L([1-9]\d*)(?:-L([1-9]\d*))?", link.fragment)
                if lines:
                    start, end = int(lines[1]), int(lines[2] or lines[1])
                    if not start <= end <= len(target.read_text().splitlines()):
                        errors.append(f"{path} links to missing source lines {url}")

    errors.extend(f"Link {guide.name} from {architecture}" for guide in sorted(guides))
    walkthrough = architecture.read_text()
    labels = set()
    for label, examples in re.findall(r"^\| ([A-Z][a-z]+) \| ([^|]+) \|", walkthrough, re.M):
        labels.add(label.lower())
        for relation in re.findall(r"`([a-z_]+)`", examples):
            if graph.PROVENANCE.get(relation, "static") != label.lower():
                errors.append(f"Refresh provenance for {relation} in {architecture}")
    if not set(graph.PROVENANCE.values()) <= labels:
        errors.append(f"Document every evidence label in {architecture}")
    errors.extend(check_shadow())

    for doc in ("README.md", "CHANGELOG.md", "architecture/CONTEXT.md", "architecture/COMPILER.md"):
        if "format " + engine.INDEX_FORMAT not in Path(doc).read_text().lower():
            errors.append(f"Refresh index upgrade instructions in {doc}")
    readme = Path("README.md").read_text()
    if f"exposes {len(graph.TOOLS)} read-only MCP tools" not in readme:
        errors.append("Refresh the README MCP tool count")
    errors.extend(check_tool_inputs(readme, graph.TOOLS))
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked {count} local references and {len(graph.TOOLS)} MCP tools and their inputs")


if __name__ == "__main__":
    check()
