"""Stateless incident navigation. Each call uses the caller's scoped read snapshot."""

from datetime import datetime, timedelta, timezone
from urllib.parse import urlsplit

from depvoyage.correlation import correlate, http_key
from depvoyage.incidents import diagnose_incident
from depvoyage.root_cause import GENERIC, REASONS, statement_context

MECHANISMS = tuple(sorted(REASONS))
SCOPE = (
    "A failed span identifies a symptom. Ancestry, matching URLs, changes and static dependencies "
    "are leads only. Verify the deployed configuration and execution before attributing a fault."
)


def _rank(finding):
    # Prioritize actionable evidence without breaking ties in the diagnosis itself.
    return (
        finding["cause"] in GENERIC or not finding["cause"],
        not any(s["deployment"] == "match" for s in finding["sources"]),
        -len(finding["support"].get(finding["cause"], [])),
        finding["site"],
    )


def _summary(report):
    analysis = report["analysis"]
    site = analysis["primary_site"]
    return dict(
        status=analysis["status"],
        primary=report["evidence"][site] if site is not None else None,
        gaps=analysis["gaps"],
        candidates=len(analysis["findings"]),
        scope=SCOPE,
    )


def _sites(report):
    for f in sorted(report["analysis"]["findings"], key=_rank):
        yield report["evidence"][f["site"]]["span"], f


def _find(report, span):
    for key, finding in _sites(report):
        if span == key:
            return finding
    raise ValueError("Expected a visible candidate span. Refresh start_investigation.")


def _step(report, span, finding):
    site = report["evidence"][finding["site"]]
    instant = datetime(1970, 1, 1, tzinfo=timezone.utc) + timedelta(microseconds=site["at"] // 1000)
    return dict(
        observation_context=dict(
            node="service:" + site["service"],
            environment=site["environment"],
            as_of=instant.isoformat(),
        ),
        span=span,
        service=finding["service"],
        mechanisms=sorted(finding["support"]),
        check=finding["next_check"],
        tool="trace_failure_cause",
        arguments={k: site[k] for k in ("trace", "environment", "span")},
    )


def start_investigation(db, trace, environment):
    report = diagnose_incident(db, trace, environment)
    queue = [_step(report, span, f) for span, f in _sites(report)]
    return dict(**_summary(report), queue=queue[:10], more=len(queue) > 10)


def next_investigation_step(db, trace, environment, after=None):
    report = diagnose_incident(db, trace, environment)
    sites = _sites(report)
    if after is not None:
        for span, _ in sites:
            if span == after:
                break
        else:
            raise ValueError("Unknown previous candidate span")
    step = next((_step(report, span, f) for span, f in sites), None)
    return dict(**_summary(report), step=step)


def _evaluate(report, f, mechanism):
    support = f["support"]
    contrary = set(support) - GENERIC - {mechanism}
    if mechanism in GENERIC:
        contrary = set()
    facts = report["evidence"]
    supported = [facts[i] for i in support.get(mechanism, [])]
    conflicts = {k: [facts[i] for i in support[k]] for k in sorted(contrary)}
    if supported and conflicts:
        verdict = "conflicting"
    elif not supported:
        verdict = "unsupported"
    elif report["analysis"]["primary_site"] == f["site"] and f["cause"] == mechanism:
        verdict = "likely"
    else:
        verdict = "observed_only"
    return dict(mechanism=mechanism, verdict=verdict, support=supported, alternatives=conflicts)


def evaluate_hypothesis(db, trace, environment, span, mechanism):
    report = diagnose_incident(db, trace, environment)
    f = _find(report, span)
    return dict(**_summary(report), **_evaluate(report, f, mechanism), next_check=f["next_check"])


def _workloads(db, caller, url):
    """Only follow explicit namespaced cluster DNS within the candidate caller's repository."""
    from depvoyage.graph import walk

    address = urlsplit(url)
    host = address.hostname.removesuffix(".cluster.local")
    if not host.endswith(".svc") or len(host.split(".")) != 3:
        return []
    try:
        port = address.port
    except ValueError:
        return []
    if port is None:
        port = 443 if address.scheme == "https" else 80
    repo = caller["path"].partition("/")[0]
    node = f"k8s-dns:{repo}/{host}:{port}"
    result = walk(db, [node], 2, "forward", relations={"service_dns", "selects_workload"})
    return result["evidence"]


def _walk(db, report, finding):
    from depvoyage.graph import code_slice

    facts = report["evidence"]
    links = {http_key(link): link["callers"] for link in report["reconciliation"]}
    hops = []
    remaining = 3
    limited = len(finding["ancestry"]) > 10
    for index in finding["ancestry"][:10]:
        event = facts[index]
        callers = links.get(http_key(event), [])
        sources = finding["sources"] if index == finding["site"] else correlate(db, event, callers)
        hop = dict(event=event, sources=sources, dependencies=[])
        hops.append(hop)
        for source in sources:
            if source["kind"] == "frame" and source["deployment"] != "mismatch":
                hop["frame_context"] = statement_context(db, source)
        if not callers:
            continue
        if len(callers) != 1:
            hop["skip"] = "ambiguous_endpoint"
            continue
        caller = callers[0]
        if any(s["deployment"] == "mismatch" for s in sources if s["kind"] == "http_call"):
            hop["skip"] = "revision_mismatch"
            continue
        if index != finding["site"]:
            caller = dict(caller, context=statement_context(db, caller))
        hop["caller"] = caller
        hop["workload_candidates"] = _workloads(db, caller, event["url"])
        if not remaining or len(caller["source"]) > 512:
            limited = True
            continue
        remaining -= 1
        walk = code_slice(db, caller["source"], "backward", depth=3)
        hop["dependencies"] = walk["evidence"][:8]
        limited |= walk["truncated"] or len(walk["evidence"]) > 8
    return dict(hops=hops, walk_limited=limited)


def trace_failure_cause(db, trace, environment, span):
    report = diagnose_incident(db, trace, environment)
    f = _find(report, span)
    return dict(**_summary(report), **_walk(db, report, f), next_check=f["next_check"])


def explain_root_cause(db, trace, environment):
    report = diagnose_incident(db, trace, environment)
    branches = []
    for span, f in list(_sites(report))[:3]:
        branch = dict(
            span=span,
            explanation=f["explanation"],
            next_check=f["next_check"],
            hypotheses=[_evaluate(report, f, m) for m in sorted(f["support"])],
            **_walk(db, report, f),
        )
        event = report["evidence"][f["site"]]
        branch["service_context"] = [
            row
            for row in report["evidence"]
            if row.get("trace") is None and row["service"] == event["service"]
        ]
        if f["cause"] == "timeout":
            branch["configuration_leads"] = [
                s
                for s in f["sources"]
                if s["kind"] == "timeout_setting"
                and s["deployment"] == "match"
                and "changed_from" in s
                and "skip" not in branch["hops"][0]
            ]
            if branch["configuration_leads"]:
                branch["explanation"] += (
                    " A timeout setting linked to a possible caller changed at the deployed revision."
                    " Confirm the effective deadline and compare it with observed latency."
                )
        branches.append(branch)
    analysis = report["analysis"]
    return dict(
        **_summary(report),
        branches=branches,
        more=len(analysis["findings"]) > len(branches),
        resends=[
            dict(outcome=g["outcome"], attempts=[report["evidence"][i] for i in g["attempts"]])
            for g in analysis["http_resends"]
        ],
    )
