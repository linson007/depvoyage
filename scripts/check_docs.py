"""Check local Markdown links and the documented MCP tool list from a checkout."""

import re
import subprocess
from pathlib import Path
from urllib.parse import unquote, urlsplit

from depvoyage import engine, graph


def check():
    errors = []
    count = 0
    files = subprocess.check_output(["git", "ls-files", "-z", "*.md"], text=True)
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
            count += 1
            if not target.exists():
                errors.append(f"{path} links to missing {url}")
            elif link.fragment and target.suffix == ".md":
                headings = re.findall(r"^#{1,6} (.+)$", target.read_text(), re.M)
                anchors = {re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-") for h in headings}
                if unquote(link.fragment) not in anchors:
                    errors.append(f"{path} links to missing heading {url}")

    for doc in ("README.md", "CHANGELOG.md", "architecture/CONTEXT.md", "architecture/COMPILER.md"):
        if "format " + engine.INDEX_FORMAT not in Path(doc).read_text().lower():
            errors.append(f"Refresh index upgrade instructions in {doc}")
    tools = {tool["name"] for tool in graph.TOOLS}
    if f"exposes {len(tools)} read-only MCP tools" not in Path("README.md").read_text():
        errors.append("Refresh the README MCP tool count")
    documented = set(re.findall(r"^\| `([a-z_]+)` \|", Path("README.md").read_text(), re.M))
    if tools != documented:
        errors.append(f"README tool differences: {sorted(tools ^ documented)}")
    if errors:
        raise SystemExit("\n".join(errors))
    print(f"Checked {count} local references and {len(tools)} MCP tools")


if __name__ == "__main__":
    check()
