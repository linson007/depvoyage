"""Offline direct dependency declarations. Never evaluate build scripts or fetch packages."""

import json
import re
from pathlib import Path

from depvoyage.json_util import unique

MANIFESTS = {"package.json", "pyproject.toml", "requirements.txt", "build.gradle", "build.gradle.kts"}


def python_package(spec):
    if isinstance(spec, str):
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9_.-]*)(?=\s*(?:$|\[|[<>=~!;@#]))", spec)
        if match:
            return "pypi:" + re.sub(r"[-_.]+", "-", match[1].lower())
    return None


def dependencies(path, source):
    owner = "file:" + path
    name = Path(path).name
    if name == "package.json":
        data = json.loads(source, object_pairs_hook=unique)
        if not isinstance(data, dict):
            raise ValueError("Expected a package object")
        for key in ("name", "dependencies", "optionalDependencies", "peerDependencies"):
            entries = data.get(key, {})
            if key == "name":
                entries = [entries] if isinstance(entries, str) else []
            elif not isinstance(entries, dict):
                raise ValueError("Expected dependency mapping")
            for item in entries:
                if re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", item):
                    package = "npm:" + item
                    if key == "name":
                        yield package, "provided_by", owner, 1
                    else:
                        yield owner, "depends_on", package, 1
        return
    if name == "pyproject.toml":
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib  # type: ignore[import-not-found]
        project = tomllib.loads(source).get("project", {})
        if not isinstance(project, dict) or not isinstance(project.get("dependencies", []), list):
            raise ValueError("Expected project dependency list")
        package = python_package(project.get("name"))
        if package:
            yield package, "provided_by", owner, 1
        for spec in project.get("dependencies", []):
            package = python_package(spec)
            if package:
                yield owner, "depends_on", package, 1
        return
    block = False
    for line, text in enumerate(source.splitlines(), 1):
        text = text.strip()
        if name == "requirements.txt":
            package = python_package(text)
            if package:
                yield owner, "depends_on", package, line
        elif name == "go.mod":
            text = text.partition("//")[0].strip()
            if text in ("require (", ")"):
                block = text != ")"
                continue
            match = re.fullmatch(r"([\w./~-]+)\s+v[\w.+-]+", text if block else text.removeprefix("require "))
            if match and (block or text.startswith("require ")):
                yield owner, "depends_on", "gomod:" + match[1], line
        else:
            match = re.match(
                r"""(?:implementation|api|runtimeOnly)\s*\(?\s*["']([\w.-]+:[\w.-]+)(?::[\w.+-]+)?["']""",
                text,
            )
            if match:
                yield owner, "depends_on", "maven:" + match[1], line
