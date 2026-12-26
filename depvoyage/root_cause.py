"""Deterministic failure explanations from scoped observations and indexed code."""

from depvoyage.correlation import correlate, history
from depvoyage.flow import inspect_flow

# Match complete error types only. Never use arbitrary messages or stack traces.
TYPES = {
    "timeout": (
        "TimeoutError",
        "TimeoutException",
        "ReadTimeout",
        "SocketTimeoutException",
        "DeadlineExceeded",
        "ETIMEDOUT",
    ),
    "connection_refused": ("ConnectionRefusedError", "ECONNREFUSED"),
    "dns_failure": ("UnknownHostException", "ENOTFOUND", "EAI_AGAIN"),
    "invalid_payload": ("JSONDecodeError", "JsonParseException", "ValidationError"),
    "missing_key": ("KeyError",),
    "null_reference": ("NullPointerException",),
    "memory_exhaustion": ("OutOfMemoryError", "MemoryError", "OOMKilled"),
}
BY_TYPE = {alias.casefold(): kind for kind, aliases in TYPES.items() for alias in (kind, *aliases)}
REASONS = {
    "timeout": (
        "An operation exceeded its deadline",
        "Compare caller deadlines, retries and downstream latency.",
    ),
    "connection_refused": (
        "A connection was refused",
        "Verify the destination port, listener and service routing.",
    ),
    "dns_failure": (
        "Name resolution failed",
        "Check the configured hostname and DNS records from the caller.",
    ),
    "invalid_payload": (
        "Parsing or validation failed",
        "Compare the failing input with the deployed schema.",
    ),
    "missing_key": (
        "A required lookup key was missing",
        "Check the failing lookup against input and configuration keys.",
    ),
    "null_reference": (
        "A null reference was dereferenced",
        "Check initialization and nullable inputs at the failing operation.",
    ),
    "memory_exhaustion": (
        "The process ran out of memory",
        "Compare process memory, container limits and workload size.",
    ),
    "authentication": (
        "The request lacked valid authentication",
        "Verify credential validity and the intended audience.",
    ),
    "authorization": ("The server refused permission", "Review the caller grants and endpoint policy."),
    "rate_limit": ("The server reported too many requests", "Check quotas and retry timing."),
    "unavailable": ("The service reported unavailability", "Inspect target readiness and capacity."),
    "request_rejected": (
        "The server rejected the request",
        "Check the operation, route and request contract.",
    ),
    "server_error": (
        "The server returned an error",
        "Obtain the downstream trace and server-side error details.",
    ),
}


def mechanism(value):
    if isinstance(value, str):
        return BY_TYPE.get(value.rsplit(".", 1)[-1].casefold())


def http_reason(code):
    if code is None:
        return None
    return {
        401: "authentication",
        403: "authorization",
        408: "timeout",
        429: "rate_limit",
        503: "unavailable",
        504: "timeout",
    }.get(code, "server_error" if code >= 500 else "request_rejected")


def code_context(db, links, failed):
    """Annotate at most ten matching call sites, always through the scoped view."""
    remaining = 10
    for link in links:
        if link["url"] not in failed:
            continue
        for caller in link["callers"]:
            if not caller["path"].endswith((".py", ".java", ".ts", ".go")) or not remaining:
                continue
            remaining -= 1
            context = statement_context(db, caller)
            if context:
                caller["context"] = context


def statement_context(db, source):
    """Require a unique statement at the cited location."""
    try:
        flow = inspect_flow(db, source["path"], source["line"])
    except ValueError:
        return None
    nodes = {r["id"]: r for r in flow.get("nodes", [])}
    hits = [r for r in nodes.values() if r["id"] > 1 and r["line"] == source["line"]]
    if len(hits) != 1:
        return None
    node = hits[0]
    return {
        "function": flow["name"],
        "controls": [[nodes[n]["line"], branch] for n, branch in node["controls"]],
        "definitions": [[name, nodes[n]["line"]] for name, n in node["definitions"]],
    }


def failure_branches(findings):
    """Identify forks in the visible failure ancestry without inferring temporal overlap."""
    children = {}
    for finding in findings:
        chain = finding["ancestry"]
        for child, parent in zip(chain, chain[1:]):
            children.setdefault(parent, set()).add(child)
    return [
        {"parent": p, "children": sorted(nodes)} for p, nodes in sorted(children.items()) if len(nodes) > 1
    ]


def http_resends(facts, spans, truncated):
    """Require explicit resend evidence. Canonical endpoints alone cannot identify retries."""
    groups = {}
    for i in spans.values():
        site = facts[i]
        if "method" in site:
            key = (site.get("parent"), site["service"], site["url"], site["method"])
            groups.setdefault(key, []).append(i)

    results = []
    for (parent, _, _, _), sites in groups.items():
        rows = [facts[i] for i in sites]
        counts = [row.get("resend", 0) for row in rows]
        if not any(counts):
            continue
        outcome = "ambiguous"
        if (
            not truncated
            and parent in spans
            and counts == list(range(len(rows)))
            and all(
                a.get("end", 0) and a["end"] <= b["at"] and a["at"] < b["at"] for a, b in zip(rows, rows[1:])
            )
            and all(row["error"] for row in rows[:-1])
        ):
            if rows[-1]["error"]:
                outcome = "repeated_failure"
            elif rows[-1].get("ok") and not any(k in rows[-1] for k in ("failure", "http_status")):
                outcome = "subsequent_success"
        results.append({"attempts": sites, "outcome": outcome})
    return results


GENERIC = {"server_error", "request_rejected"}


def explain(db, facts, candidates, links, missing, truncated):
    """Indexes refer to the original evidence array, never a reordered copy."""
    spans = {f["span"]: i for i, f in enumerate(facts) if f["kind"] == "span"}
    by_url = {entry["url"]: i for i, entry in enumerate(links)}
    code_context(db, links, {facts[i].get("url") for i in candidates})
    gaps = []
    if truncated:
        gaps.append("truncated_evidence")
    if missing:
        gaps.append("missing_parents")
    if sum("parent" not in facts[i] for i in spans.values()) > 1:
        gaps.append("disconnected_roots")
    if any(not f["error"] and ("failure" in f or "http_status" in f) for f in facts if f["kind"] == "span"):
        gaps.append("unmarked_error_details")
    resends = http_resends(facts, spans, truncated)
    findings = []
    for i in candidates:
        site = facts[i]
        chain = [i]
        while facts[chain[-1]].get("parent") in spans:
            chain.append(spans[facts[chain[-1]]["parent"]])
        if any(not facts[n]["error"] for n in chain[1:]) and "unmarked_ancestor" not in gaps:
            gaps.append("unmarked_ancestor")

        causes = {}

        def support(name, ref):
            if name and ref not in causes.setdefault(name, []):
                causes[name].append(ref)

        support(site.get("failure"), i)
        support(http_reason(site.get("http_status")), i)
        for j, signal in enumerate(facts):
            if (
                signal["kind"] == "log"
                and signal.get("trace") == site["trace"]
                and signal.get("span") == site["span"]
                and signal["service"] == site["service"]
            ):
                support(mechanism(signal["signal"]), j)

        # A generic HTTP response adds context but cannot overrule a specific exception.
        specific = set(causes) - GENERIC
        choices = sorted(specific or causes)
        cause = choices[0] if len(choices) == 1 else None
        if cause:
            reason, check = REASONS[cause]
            detail = reason + " in " + site["service"] + "."
            if "http_status" in site:
                detail += f" HTTP {site['http_status']} was recorded."
        elif choices:
            detail = "The span and its linked diagnostics suggest different failure mechanisms."
            check = "Resolve conflicting signals using the original span and its linked logs."
        else:
            detail = "The failed span has no recognized failure mechanism."
            check = "Collect a structured error type, HTTP response status or span-linked exception."
        ancestors = list(dict.fromkeys(facts[n]["service"] for n in chain[1:] if facts[n]["error"]))
        if ancestors:
            detail += " Failed ancestor services include " + ", ".join(ancestors) + "."
        link = by_url.get(site.get("url"))
        sources = correlate(db, site, links[link]["callers"] if link is not None else [])
        if any(s["deployment"] == "mismatch" for s in sources):
            check = "Index the deployed revision before attributing a code change. " + check
        elif cause == "timeout" and any(
            s["kind"] == "timeout_setting" and "changed_from" in s for s in sources
        ):
            check = "Verify the changed timeout setting against the deployed configuration. " + check
        findings.append(
            dict(
                site=i,
                sources=sources,
                prior_failures=history(db, site) if len(findings) < 10 else [],
                service=site["service"],
                cause=cause,
                support=causes,
                ancestry=chain,
                reconciliation=by_url.get(site.get("url")),
                explanation=detail,
                next_check=check,
            )
        )

    for group in resends:
        attempts = set(group["attempts"])
        affected = [f for f in findings if attempts.intersection(f["ancestry"])]
        if not affected or group["outcome"] == "repeated_failure":
            continue
        recovered = group["outcome"] == "subsequent_success"
        reason = "later_success" if recovered else "ambiguous_resends"
        if reason not in gaps:
            gaps.append(reason)
        for finding in affected:
            finding["next_check"] = (
                "A later attempt reported success. Check whether the earlier failure affected the request. "
                if recovered
                else "Verify attempt ordering and the final response before attributing this failure. "
            ) + finding["next_check"]

    if not candidates:
        status = "inconclusive" if gaps else "no_observed_failure"
    elif gaps:
        status = "inconclusive"
    elif len(findings) > 1:
        status = "multiple_candidates"
    elif findings[0]["cause"] in GENERIC:
        status = "inconclusive"
    elif not findings[0]["cause"]:
        status = "conflicting_evidence" if findings[0]["support"] else "inconclusive"
    else:
        status = "likely"
    return dict(
        status=status,
        primary_site=candidates[0] if status == "likely" else None,
        gaps=gaps,
        findings=findings,
        failure_branches=failure_branches(findings),
        http_resends=resends,
    )
