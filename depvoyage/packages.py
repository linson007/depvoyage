"""Offline direct dependency declarations. Never evaluate build scripts or fetch packages."""

import json
import re
from pathlib import Path

from depvoyage.json_util import unique

MANIFESTS = {
    "package.json",
    "pyproject.toml",
    "requirements.txt",
    "build.gradle",
    "build.gradle.kts",
    "libs.versions.toml",
}


def python_package(spec):
    if isinstance(spec, str):
        match = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9_.-]*)(?=\s*(?:$|\[|[<>=~!;@#]))", spec)
        if match:
            return "pypi:" + re.sub(r"[-_.]+", "-", match[1].lower())
    return None


VERSION = re.compile(r"[\w.*^~<>=!|, +-]{1,80}")


def requested(owner, package, version, line):
    """Keep a declared range as written. It may differ from the locked version."""
    if isinstance(version, str):
        version = re.sub(r"\s+", " ", version.strip())
        if version and VERSION.fullmatch(version):
            yield owner, "requests_version", package + "@" + version, line


def python_version(spec):
    match = re.match(r"\s*[A-Za-z0-9][\w.-]*\s*(?:\[[^\]]*\])?\s*([<>=~!][^;#@]*)", spec)
    return match[1] if match else None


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
                        yield from requested(owner, package, entries[item], 1)
        version = data.get("version")
        if isinstance(data.get("name"), str) and isinstance(version, str) and VERSION.fullmatch(version):
            if re.fullmatch(r"(?:@[\w.-]+/)?[\w.-]+", data["name"]):
                yield owner, "provides_version", "npm:" + data["name"] + "@" + version, 1
        return
    if name == "libs.versions.toml":
        try:
            import tomllib
        except ImportError:
            import tomli as tomllib  # type: ignore[import-not-found]
        document = tomllib.loads(source)
        versions = document.get("versions", {})
        for item in document.get("libraries", {}).values():
            if isinstance(item, str):
                module, _, version = item.rpartition(":")
            else:
                module = item.get("module", f"{item.get('group')}:{item.get('name')}")
                version = item.get("version")
                if isinstance(version, dict):
                    version = versions.get(version.get("ref"))
            if isinstance(module, str) and re.fullmatch(r"[\w.-]+:[\w.-]+", module):
                yield owner, "depends_on", "maven:" + module, 1
                yield from requested(owner, "maven:" + module, version, 1)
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
                yield from requested(owner, package, python_version(spec), 1)
        return
    block = False
    for line, text in enumerate(source.splitlines(), 1):
        text = text.strip()
        if name == "requirements.txt":
            package = python_package(text)
            if package:
                yield owner, "depends_on", package, line
                yield from requested(owner, package, python_version(text), line)
        elif name == "go.mod":
            text = text.partition("//")[0].strip()
            if text in ("require (", ")"):
                block = text != ")"
                continue
            match = re.fullmatch(
                r"([\w./~-]+)\s+(v[\w.+-]+)", text if block else text.removeprefix("require ")
            )
            if match and (block or text.startswith("require ")):
                yield owner, "depends_on", "gomod:" + match[1], line
                yield from requested(owner, "gomod:" + match[1], match[2], line)
        else:
            match = re.match(
                r"""(?:implementation|api|runtimeOnly)\s*\(?\s*["']([\w.-]+:[\w.-]+)(?::([\w.+-]+))?["']""",
                text,
            )
            if match:
                yield owner, "depends_on", "maven:" + match[1], line
                yield from requested(owner, "maven:" + match[1], match[2], line)
