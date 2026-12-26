"""Explicit count-only delivery. Never send source text, evidence paths or owner names."""

from __future__ import annotations

import re
from typing import Any, Callable
from urllib.parse import quote, urlsplit

from depvoyage import ci_report

NOTE = "<!-- depvoyage-mr-v1 -->"


def head_revision(report: dict[str, Any]) -> str:
    pins = report["head_revisions"]
    if len(pins) != 1 or not re.fullmatch(r"[a-f0-9]{40}", pins.get("", "")):
        raise ValueError("Publishing requires a single pinned repository at the index root.")
    return pins[""]


def check(request: Callable, api: str, slug: str, token: str, report: dict[str, Any], gate: bool) -> None:
    if not re.fullmatch(r"[\w-][\w.-]*/[\w-][\w.-]*", slug) or not token:
        raise ValueError("Specify owner/repo and GITHUB_TOKEN for a check.")
    sha = head_revision(report)
    outcome = ("failure" if ci_report.held(report) else "success") if gate else "neutral"
    headers = {
        "Authorization": "Bearer " + token,
        "Content-Type": "application/json",
        "User-Agent": "depvoyage",
        "Accept": "application/vnd.github+json",
    }
    body = dict(
        name="DepVoyage",
        head_sha=sha,
        status="completed",
        conclusion=outcome,
        output=dict(title="Dependency review", summary=ci_report.summary(report)),
    )
    request(api, "POST", f"/repos/{slug}/check-runs", body, headers)


def merge_note(request: Callable, api: str, target: str, token: str, report: dict[str, Any]) -> None:
    if not re.fullmatch(r"[1-9]\d*![1-9]\d*", target) or not token:
        raise ValueError("Specify numeric project!merge-request and GITLAB_TOKEN.")
    project, number = target.split("!")
    path = f"/projects/{project}/merge_requests/{number}"
    headers = {"PRIVATE-TOKEN": token, "Content-Type": "application/json"}
    sha = head_revision(report)
    user = request(api, "GET", "/user", None, headers)["id"]
    if type(user) is not int or user <= 0:
        raise ValueError("Missing account identity.")
    body = {"body": f"{NOTE}\nReview of `{sha}`\n\n" + ci_report.summary(report)}
    for page in range(1, 31):
        notes = request(api, "GET", f"{path}/notes?per_page=100&page={page}", None, headers)
        prior = next(
            (n["id"] for n in notes if n["author"]["id"] == user and n["body"].startswith(NOTE)), None
        )
        if prior or len(notes) < 100:
            if (request(api, "GET", path, None, headers).get("diff_refs") or {}).get("head_sha") != sha:
                raise ValueError("Merge request changed. Rebuild the head index.")
            if prior:
                request(api, "PUT", f"{path}/notes/{int(prior)}", body, headers)
            else:
                request(api, "POST", path + "/notes", body, headers)
            return
    raise ValueError("Too many merge request notes to verify prior delivery.")


def link(root: str, item: dict[str, Any], report: dict[str, Any]) -> str:
    """Only link candidates in a pinned repository. Never link shared-graph paths."""
    if not re.fullmatch(r"https://[A-Za-z0-9.-]+(?:/[\w.-]+)+", root) or ".." in urlsplit(root).path.split(
        "/"
    ):
        raise ValueError("Use an HTTPS repository URL without credentials, query or fragment.")
    pins = report[item["side"] + "_revisions"]
    path = item["path"]
    if (
        len(pins) != 1
        or not re.fullmatch(r"[a-f0-9]{40}", pins.get("", ""))
        or any(part in ("", ".", "..") for part in path.split("/"))
        or "\\" in path
    ):
        raise ValueError("Evidence links require a pinned single-repository comparison.")
    return f" [source]({root}/blob/{pins['']}/{quote(path)}#L{int(item['line'])})"
