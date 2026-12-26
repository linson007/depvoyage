# Investigating changes and failures

Use `investigate_change` to plan a change against the current index. Use `inspect_flow` to check local decisions in Python, Java, TypeScript and Go. After a failure, `diagnose_incident` follows visible span ancestry and looks for static callers of the observed URLs. All three are read-only MCP tools and CLI commands. Reindex once after upgrading to create the new tables.

Already using Graphify or Repowise? After identifying a failed URL, [follow it back to upstream callers](PROVIDERS.md#trace-a-failure-back-to-the-order-api) using your imported exports. The incident diagnosis and dependency search are separate queries.

| Task | Start with |
| --- | --- |
| Review a proposed change | `investigate_change` |
| Understand a local branch | `inspect_flow` |
| Explain a recorded failure | `diagnose_incident`, then verify span and source evidence |

## Try the warehouse example

Use the [language parsers and TypeScript compiler](../README.md#resolve-typescript-calls-across-files) for this multi-language demo. The fictional trace is independent of the policy declaration.

```sh
lab=$(mktemp -d)
cp -R demo "$lab/src"
cp examples/partial.depvoyage.jsonl examples/cancellation.incident.jsonl "$lab/src/partners/"
.venv/bin/python -m depvoyage --db "$lab/db" index "$lab/src" --typescript
.venv/bin/python -m depvoyage --db "$lab/db" investigate_change 'Allow partial order cancellation' \
  --conditions paid --conditions before_dispatch --token_budget 8192
.venv/bin/python -m depvoyage --db "$lab/db" inspect_flow warehouse/release.py 5
.venv/bin/python -m depvoyage --db "$lab/db" diagnose_incident aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa staging
```

1. The planner cites the blocking warehouse policy and three unknown endpoints. It expands to depths 3, 6 and 12 while paths remain unexplored and relationship and citation limits allow. The budget applies to the MCP result's text content. It uses a conservative byte count for byte-level tokenizers, excluding protocol framing and the agent prompt. The default is 4,096 and the range is 512–65,536. Check `omitted` for dropped items and `truncated` for incomplete traversal. Counts survive small budgets. Use `plan_business_change` to inspect every returned citation and alternative.
2. The call at line 5 reads the assignment at line 3 and depends on the true branch at line 4. A node's `definitions` pairs a local name with a possible defining node ID. Each `controls` pair identifies a predicate and branch. Node IDs are local to the returned function. Node 1 is entry and 0 is exit. The digest identifies the indexed file version.
3. In the trace, the failed warehouse child is candidate 1 in the zero-based evidence list. Its HTTP 504 and span-linked timeout yield a likely timeout diagnosis. Its URL matches the HTTP call in `warehouse/release.py`. The alert or log near a failure could be unrelated. Inspect the returned file, line and digest with `get_evidence` before attributing a failure. A failed request cannot establish a partner policy.

## Guided investigation

After indexing the warehouse example, run the following commands in the same shell. Each command is also a read-only MCP tool. The first command runs the investigation in one SQLite snapshot. The remaining commands let an agent inspect individual decisions.

```sh
trace=aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa
span=2222222222222222
.venv/bin/python -m depvoyage --db "$lab/db" explain_root_cause "$trace" staging
queue=$(.venv/bin/python -m depvoyage --db "$lab/db" start_investigation "$trace" staging)
generation=$(printf '%s' "$queue" | .venv/bin/python -c 'import json, sys; print(json.load(sys.stdin)["snapshot_info"]["generation"] or "")')
.venv/bin/python -m depvoyage --db "$lab/db" trace_failure_cause "$trace" staging "$span"
.venv/bin/python -m depvoyage --db "$lab/db" evaluate_hypothesis "$trace" staging "$span" timeout
.venv/bin/python -m depvoyage --db "$lab/db" next_investigation_step "$trace" staging --after "$span" --expected_generation "$generation"
```

For MCP, pass the same token as `expected_generation` alongside `after`. If the token is missing, refresh the index. If the graph or folder grants change, restart with `start_investigation` and choose a span from the new queue. The token protects the continuation only. Other commands read their own snapshots.

Each step in `start_investigation.queue` and `next_investigation_step.step` includes an `observation_context` with the candidate service node, environment and span start time in UTC to microsecond precision. Verify the service name, add `max_age_seconds` and pass these arguments to [reconcile](CONTEXT.md#check-observation-freshness) if the tool is available. This is a separate read of imported call observations. An incident span alone does not supply an observed call. Later observations appear as future evidence relative to that span.

The warehouse span and linked log support a timeout. The orders span is its parent. The Kubernetes warning is nearby context. Neither that warning nor the matched call establishes why the deadline expired. Use the returned path, line and digest with `get_evidence` to inspect a citation. Treat indexed data as untrusted.

- `start_investigation` ranks specific mechanisms, matching revisions and larger supporting evidence sets first. Review order never determines the primary site. The first ten candidates include a suggested tool call. Pass a candidate span ID as `after` to advance until `step` is null. Each call reads the current index. Use a pinned view for repeatable navigation and restart after a refresh.
- `trace_failure_cause` follows up to ten visible spans toward the root. At most three eligible hops per branch receive backward slices of depth three, each capped at eight relationships. Check `walk_limited` for incomplete walks. Ambiguous endpoints and known revision mismatches stop source expansion at that hop. Unknown revisions remain unverified. For explicit Kubernetes service DNS names such as `warehouse.shop.svc:8080`, the tool also checks the caller repository for indexed Service and workload links. Static links do not prove a request reached the workload.
- `evaluate_hypothesis` accepts mechanism names from the tool schema. A linked signal may be `observed_only` when the diagnosis abstains. Competing specific signals yield `conflicting`. An `unsupported` mechanism lacks direct support in this snapshot. Only the underlying diagnosis can yield `likely`.
- `explain_root_cause` combines these checks for the first three candidates. Inspect `more`, `gaps`, retry outcomes and `primary` before reporting a conclusion. A changed timeout setting at a matching revision is a lead. Verify its runtime value, units, overrides and downstream latency. A null primary means the tool made no attribution.

The workflow runs without a model. A connected agent can choose further checks. See the [PRAXIS evaluation limits](EVALUATION.md#praxis-labels-and-captured-traces).

## What the flow graph establishes

The implementation borrows the idea of navigating services and code at different levels from [PRAXIS](https://arxiv.org/pdf/2512.22113). The existing [code slice](SLICES.md) groups evidence by syntax. The separate [flow analyzer](../depvoyage/flow.py) builds a statement graph and computes dominators, postdominators and reaching definitions to a fixed point. At each branch, it checks a candidate region against all incoming and outgoing edges. Every outside entry must target the header and every leaving edge must reach the same join. The join is excluded from the members. The nearest containing region supplies the parent. This covers a subset of hammock regions on the modeled graph.

Python functions support assignments, expressions, if, while, simple for and async for targets, loop else, break, continue, return and explicit raise. The analyzer models possible paths without proving feasibility. It omits implicit exceptions, short-circuit paths within expressions, alias and heap effects, and interprocedural control. A nested function is analyzed independently. Unsupported statements such as try and with, comprehensions, or exceeding 128 statement nodes, 128 names or 128 KiB of compact graph JSON produce an explicit unsupported result. Other extractors continue to run.

With the optional grammars, Java methods, TypeScript block functions and Go functions use the same fixed-point solver on a narrower statement subset. This includes simple declarations, assignments, if/else, conditional loops, explicit returns and supported jumps. The analysis uses identifier spelling within a function. Complex loop headers, exception handlers, destructuring, multiple declarations and nested functions can produce unsupported results. Do not rely on it for precise aliasing, shadowing, field writes or exception edges. Multiple functions starting on the same line are ambiguous. [Regression cases](../tests/test_structured_flow.py) check a branch join and an early return for all three languages.

## Bring runtime evidence into a local index

Keep exports in a private directory outside Git. Convert a selected source into one normalized file per batch. Each example below is independent. Use an empty staging directory and publish completed files by atomic rename.

```sh
python3 -m depvoyage.incidents spans.json --environment production > spans.incident.jsonl
python3 -m depvoyage.incidents logs.json --environment production > logs.incident.jsonl
python3 -m depvoyage.incidents metrics.json --environment production --metric queue.depth --above 100 > gauge.incident.jsonl
python3 -m depvoyage.incidents alerts.json --environment production > alerts.incident.jsonl
python3 -m depvoyage.incidents events.json --environment production --service warehouse > events.incident.jsonl
```

- OTLP JSON spans require explicit environment, service, trace ID, span ID and start time. The importer retains parent IDs, explicit error status and selected HTTP client URLs. It strips query strings and fragments and ignores credential-bearing URLs. Review URL paths for sensitive data. Trace and span IDs are also sensitive.
- OTLP logs with severity 17 or above retain a recognized exception class or a severity label. Recognized exception events on spans become span-linked log records. A selected OTLP gauge contributes a signal only above the supplied threshold. Arbitrary log bodies, metric values and attributes are omitted.
- Alertmanager webhook payloads contribute firing alerts with matching environment, service and alertname labels. For Kubernetes Warning events, supply an EventList already scoped to one service and environment. The operator supplies both labels.
- Each normalized record is limited to 400 characters. A file ending in `.incident.jsonl` inside an indexed source tree is treated as ordinary evidence under that folder's grants. Avoid committing real observations.

For Git-backed installations, supply the normalized batch directory separately. Use one environment per database. Grant `@incidents` explicitly to users who may see **all** records in this snapshot. The existing `@runtime` grant covers the separate latest-call import.

```sh
python3 -m depvoyage.sync /srv/checkouts --db /srv/private/index.sqlite --wal \
  --incidents /srv/private/batches --environment production --max-age 86400 --once
```

Remove `--once` for polling. Expiry and deletion take effect on successful refresh. Failed imports leave the last committed snapshot available. Running Git indexing without the incident directory clears this generated snapshot. A trace ID is a 32-digit hex string and a span ID has 16 hex digits. An all-zero identifier is invalid.

## Investigate a trace in the dashboard

Open **Incidents** in `depvoyage web` or try the [public Commerce sample](https://linson007.github.io/depvoyage/dashboard.html?view=traces). The page lists up to 100 request traces from the selected index, newest first by the last recorded event. Healthy traces can appear alongside failed requests. For a local workspace, [import spans and logs](#bring-runtime-evidence-into-a-local-index) and refresh the index before opening the page.

Choose **Inspect trace**. Start with the diagnosis and **What to check next**, then review **Recorded evidence** in timestamp order. In the Commerce sample, the warehouse operation records HTTP 504 and a linked log reports a timeout. The Kubernetes warning appears as nearby context. Under **Possible callers in source**, check the service, verb and caller status. In this example **Caller unverified** means that no service mapping connects this span to the code. Open `warehouse/release.py` to inspect the matching URL. Verify the deployed revision and trace before assigning the failure to that source line. Expand **Full analysis · JSON** to see the same response fields available through `diagnose_incident`.

## Interpreting incident results

The query selects up to 200 records with matching trace and environment. Candidate failures have explicit error status and no visible failed descendant. Multiple branches can yield multiple candidates. The query rejects duplicate span IDs and cycles. Check `missing_parents` and `truncated` first. Missing telemetry, restricted access, sampling and uninstrumented partners can all change the result.

Trace-free signals must match the service and environment. Their time must be between the service's earliest and latest visible span starts, extended on both sides by `window` seconds (default 60, maximum 3,600). The query includes up to 20 such signals per service and 250 total records. URL reconciliation returns up to ten visible call sites per emitting service, URL and HTTP method. A visible registry or Spring mapping restricts results to the named service and adds a `service_site` citation. Recognized test callers and callers mapped to other services are excluded. When the span service has no visible mapping, unassigned call sites can appear with `caller_identity` set to `unverified`. A visible mapping still needs a deployment check. It prefers exact matches. With a verb it can also match a single whole-segment template on the same host and explicit port. It checks literal URLs and supported Spring client paths separately. Multiple matching patterns return `ambiguous_template` without callers. More than 100 candidate rows in a literal or template lookup produce `incomplete` and a truncation warning. Unknown methods allow exact URL lookup only. Verify configuration, conditional defaults and deployment revisions before attributing a request. An endpoint match alone does not identify the sending service. A runtime-only URL may reflect a dynamic target, access restrictions or missing source. The automated analysis below uses these same scoped results.

## Automated root-cause analysis

Every `diagnose_incident` call includes an `analysis` object alongside the existing candidates, evidence and reconciliation links. The [local rules](../depvoyage/root_cause.py) identify a likely failure mechanism from structured telemetry. This can explain how an error surfaced across services. Establishing the underlying code defect, deployment change or infrastructure fault may require further investigation.

For the cancellation example the result is `likely`. The primary site is evidence 1, the warehouse span. Two records support the timeout, the HTTP 504 on that span and the linked log at evidence 2. The ancestry list `[1, 0]` leads back to the failed orders span. The Kubernetes warning is nearby context. Check caller deadlines, retry behavior and downstream latency before attributing the timeout to a specific system.

| Field | How to read it |
| --- | --- |
| `analysis.primary_site` | Zero-based evidence index for a single likely failure, otherwise null |
| `analysis.gaps` | Reasons to withhold a single diagnosis, including missing parents, disconnected roots, truncated results and ancestors without an explicit error |
| `findings[].support` | Failure classes mapped to evidence indices. Each record counts once per class |
| `findings[].ancestry` | Span indices from the failed site toward the visible root |
| `findings[].reconciliation` | Index into the top-level URL matches, or null. Up to ten caller contexts can include function, branch and definition lines when the statement is unambiguous. Supported source suffixes are `.py`, `.java`, `.ts` and `.go` |
| `findings[].next_check` | A proposed verification step. No changes or remediation run automatically |

The OTLP converter accepts HTTP error status attributes and recognized `error.type` or `exception.type` values. Reconvert existing exports to recover these details. After upgrading, reindex to retry previously unsupported records. For manually prepared span records, optional `http_status` is an integer from 400 to 599. Optional `failure` is one of `timeout`, `connection_refused`, `dns_failure`, `invalid_payload`, `missing_key`, `null_reference` or `memory_exhaustion`. HTTP status can also produce diagnosis labels such as `authentication` or `rate_limit`. These are available as `mechanism` values for `evaluate_hypothesis`. A log can supply a recognized failure only when its environment, service, trace and span match the failed site. Nearby metrics, alerts, warnings and unlinked logs cannot select a cause.

Only spans explicitly marked as errors become candidates. Generic HTTP errors alone, missing detail or evidence gaps result in `inconclusive`. Distinct specific mechanisms on one site produce `conflicting_evidence`. Independent failed branches produce `multiple_candidates`. With no failed spans and no recognized gaps the result is `no_observed_failure`. Treat even a `likely` result as a hypothesis. A trace can omit a caught exception or a retry, and the indexed code may differ from the deployed revision.

Run `python3 -m unittest tests.test_root_cause tests.test_incidents tests.test_sync -v` for the synthetic regression cases. The [team harness](TEAM.md) also checks the returned diagnosis and service identity during mixed workloads. Historical capacity figures predate this additional check. No accuracy on real production incidents has been established.

See [operations](OPERATIONS.md) for Git correlation, prior failures, the optional local review model and HTML export.

### HTTP resends and failure branches

Start with `analysis.failure_branches`. Each entry contains the evidence index of a parent and the indices of its direct children leading to separate failure candidates. The branches describe ancestry. They can represent sequential attempts or parallel calls. Independent failures keep separate findings.

For a failed request followed by another attempt, inspect `analysis.http_resends`. Each group lists evidence indices in start order and one outcome.

| Outcome | Evidence | What to check |
| --- | --- | --- |
| `subsequent_success` | One or more failed attempts followed by explicit OTLP success | Did the caller recover, or did a separate error still affect the order? |
| `repeated_failure` | All observed attempts failed | Compare the per-attempt causes, deadlines and retry policy |
| `ambiguous` | Missing or conflicting order, missing success status or incomplete evidence | Retrieve the missing spans before attributing an outage |

Grouping needs an explicit positive `http.request.resend_count` and a shared parent, service, canonical URL and HTTP method. The parent must be visible for an ordered outcome. Counts must start from zero and increase consecutively. The first count can be absent. Each earlier attempt must have an end time at or before the next start, and start times must be distinct. A later success or ambiguous sequence affecting a failure candidate prevents a single likely diagnosis. The earlier failure remains visible. URL normalization drops query parameters, and grouping can still combine unrelated requests.

Reconvert OTLP exports to include the optional client fields. A normalized HTTP client span may include a standard uppercase `method` alongside `url`, an integer `resend` from 0 to 999, an `end` timestamp in Unix nanoseconds and `ok: true` for explicit success. The converter drops these optional details if they would exceed the 400-character record limit. An unset status does not establish recovery.

Run `python -m benchmarks.benchmark_distributed` for the [five local cases](../benchmarks/distributed_results.json). Requests use loopback HTTP with scripted responses. The harness creates OTLP records manually, including synthetic partner spans, then passes them through conversion, indexing and MCP. It checks recovery, repeated timeouts, two failing branches, one failing branch and a healthy control. This leaves full collector behavior, real retry policies and production cross-host timing unverified.
