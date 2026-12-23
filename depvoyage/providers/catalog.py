"""Convert explicitly mapped Jira, Confluence and Backstage JSON into reviewed manifest rows."""

import argparse
import json
from pathlib import Path

from depvoyage.extractors import manifest


def unique(rows, key):
    result = {}
    for row in rows:
        name = str(key(row))
        if not name or name in result:
            raise ValueError("Missing or ambiguous catalog key")
        result[name] = row
    return result


def convert(mapping, issues=(), pages=(), entities=()):
    tickets = unique(issues, lambda issue: issue["key"])
    articles = unique(pages, lambda page: page["id"])
    components = unique(
        (e for e in entities if e["kind"] == "Component"),
        lambda e: e["metadata"].get("namespace", "default") + "/" + e["metadata"]["name"],
    )
    rows = []
    for row in mapping["capabilities"]:
        name = "capability:" + row["name"]
        rows.append({"source": name, "relation": "implements", "target": row["entry"]})
        for key in row.get("tickets", []):
            ticket = tickets[key]
            rows.append(
                {
                    "source": "alias:" + key,
                    "relation": "alias",
                    "target": name,
                    "reference": "Jira " + key + " · " + ticket["fields"]["summary"],
                }
            )
        for rule in row.get("policies", []):
            page = articles[str(rule["page"])]
            version = page["version"]["number"]
            if version != rule["version"]:
                raise ValueError("Confluence version changed. Review the policy mapping.")
            if rule["decision"] not in ("blocks", "supports"):
                raise ValueError("Expected blocks or supports")
            rows.append(
                {
                    "source": rule["endpoint"],
                    "relation": rule["decision"],
                    "target": name,
                    "conditions": rule["conditions"],
                    "expires": rule["expires"],
                    "reference": f"Confluence {page['id']} v{version} · {page['title']}",
                }
            )
    for node, key in mapping.get("owners", {}).items():
        owner = components[key]["spec"]["owner"]
        rows.append(
            {
                "source": node,
                "relation": "owned_by",
                "target": "team:" + owner,
                "reference": "Backstage " + key,
            }
        )
    result = "".join(json.dumps(row, ensure_ascii=False, separators=(",", ":")) + "\n" for row in rows)
    if any(len(line) > 400 for line in result.splitlines()):
        raise ValueError("Catalog reference exceeds evidence limit")
    list(manifest("catalog.depvoyage.jsonl", result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mapping", type=Path)
    for source in ("jira", "confluence", "backstage"):
        parser.add_argument("--" + source, type=Path)
    args = parser.parse_args()

    def load(path):
        return json.loads(path.read_text(encoding="utf8")) if path else []

    try:
        print(
            convert(load(args.mapping), load(args.jira), load(args.confluence), load(args.backstage)), end=""
        )
    except (ValueError, KeyError, TypeError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
