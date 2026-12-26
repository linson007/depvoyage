# Tracing changes and failures with Graphify and Repowise

Already using Graphify or Repowise but still switching between repositories to work out what a change affects or where a failure started? Use DepVoyage to [follow a change downstream](#how-the-plan-is-built) or [trace an issue upstream](#trace-a-failure-back-to-the-order-api). You can use either export independently.

## How the plan is built

For a managed workspace, open **Integrations** in `depvoyage web`. Enter an absolute path to a local Graphify `graph.json` or Repowise `contracts.json` export up to 128 MiB. Choose **Preview import**. DepVoyage validates the file and rolls back the preview transaction. Review added, removed, skipped and duplicate counts before confirming replacement. If the artifact, refresh or previous projection changes, preview again.

Comparable revisions must match. Attest only if you verified identical inputs where revision data is missing. Stale links stop contributing to results. Inspect the artifact digest, import time and revision pairs on the provider panel. Removal deletes that provider's projection and keeps native files. Keep previous JSON exports privately to restore by importing again against matching inputs. Shared graphs are read-only.

**DepVoyage can run on top of Graphify, Repowise or both.** Keep each tool's existing index. Import its structured export into the same DepVoyage workspace as your code. A developer or agent can then ask one question across all three sources. [Switch the inputs in the interactive example](https://linson007.github.io/depvoyage/#integrations) to see which conclusions change.

In the [Commerce dashboard](https://linson007.github.io/depvoyage/dashboard.html?view=impact), choose **Describe a change** and select **Analyze proposal**. **External systems** shows each reached partner endpoint and the policy or call site behind its status. With `paid, before_dispatch`, the warehouse policy blocks the release. With `paid` alone, the policy does not apply and the warehouse needs confirmation. **Check changed files** starts from indexed paths and answers which services and tests to review.

The [five-repository Commerce lab](#reproduce-the-five-repository-lab) reproduces the plan below, including its five review tasks. The [comparison snapshot](https://github.com/linson007/depvoyage/blob/a5894aa/benchmarks/comparison.json) was checked in on 24 December 2026.

1. **Start with the order flow.** A reviewed declaration maps partial cancellation to the order capability and `POST /v1/orders/cancel`. DepVoyage follows the Java handler to `order.cancelled`, then to the warehouse and shipping subscribers. A staging observation connects the carrier cancellation to the Go tracking service.
2. **Extend the path with Graphify.** The [shipping listener](../demo/shipping/listener.ts) imports `lookup` under the name `checkStatus`. Graphify supplies the call from `listen` to [`lookup`](../demo/shipping/status.ts). DepVoyage follows that function's HTTP call to the carrier's `/check` endpoint. The optional TypeScript compiler can resolve the same call independently.
3. **Check the contracts with Repowise.** Its export corroborates the order handler, shipping subscription and four HTTP calls on the combined path. The order route still counts as one relationship. An agent can inspect both the native and Repowise citations for it. The `/check` citation becomes reachable only when the path reaches `lookup`.
4. **Apply the business conditions.** The [reviewed WMS policy](../examples/partial.depvoyage.jsonl) blocks partial releases when the order is paid and awaiting dispatch. Warehouse integrations owns the endpoint. The carrier's three endpoints need confirmation. Neither a code call nor a contract match establishes the carrier's business policy.
5. **Inspect the result.** The [combined MCP request](#agent-interface) returns `assessment: blocked`, nine affected files, five review tasks, one blocker and three unknowns. Follow each relationship's `citations` into the response's `evidence` array. For imported evidence, pass its `key` to `provider_evidence` to inspect the source record. Resolve the WMS restriction and ask the carrier about partial cancellation before implementing the change.

### What changes with each input

All four rows use the same curated five-repository fixture, explicit conditions and default language parsers. The table counts the whole plan. The [six selected links](#comparison) measure a smaller set of relationships.

| Inputs | Relationships | Citations | Affected files | Carrier questions |
| --- | ---: | ---: | ---: | ---: |
| DepVoyage | 17 | 17 | 8 | 2 |
| + Graphify | 19 | 20 | 9 | 3 |
| + Repowise | 17 | 22 | 8 | 2 |
| + Both | 19 | 26 | 9 | 3 |

The combined plan retains 18 native, two Graphify and six Repowise citations. The extra open question is useful because it identifies an additional partner call that needs review. The blocker stays the same in all four views. Removing the declarations removes the explicit blocker. If no capability matches, inspect `discovery` for up to five visible source leads. A native file with a single unambiguous route can include a `mapping_draft`. Verify its digest with `file_at`, confirm the intended route with its owner and review the proposed declaration before adding it. Suggestions never authorize a partner action. These are [recorded example results](../benchmarks/provider_example.json) for a fictional workspace.

Already have exports? [Import them](#use-existing-exports). To generate both from scratch, [run the five-repository lab](#reproduce-the-five-repository-lab). The optional [live queries](#live-lookups) display separate search results and never update the plan automatically.

![Offline change review in native mode with the warehouse policy and workflow map](change-review.png)

## Trace a failure back to the order API

Suppose an order cancellation fails. Which team should investigate first?

1. **Find the failed request.** Run the [warehouse incident example](INVESTIGATION.md#try-the-warehouse-example). In staging, `diagnose_incident` finds a warehouse HTTP 504 and a timeout log on the same span. The URL matches the call at `warehouse/release.py:9`. This is a likely timeout. The trace alone cannot identify the deployed code revision.
2. **Check the upstream path.** Use the observed URL in the [five-repository lab](#reproduce-the-five-repository-lab) with both exports loaded. This second query uses the lab index for the same fictional code. It does not require the incident records in that index.

```sh
.venv/bin/python -m depvoyage --db "$lab/curated/index.sqlite" explore_dependencies \
  "url:https://wms.example/release" --direction backward --mode combined --depth 12
```

Repowise corroborates the HTTP call to the warehouse. Graphify corroborates the call from `release` to `release_stock`. DepVoyage follows the `order.cancelled` event back to `POST /v1/orders/cancel`. Ask Warehouse integrations to check the timeout and verify the deployed revision before attributing the incident to a change.

The backward search shows possible callers. A shared URL can have several callers. Only the recorded spans describe this particular request. Check `truncated` before treating the result as complete.

## Start with the native engine

Run these commands from the project root with the [optional language parsers](../requirements/languages.txt) installed. Use a new temporary directory to avoid overwriting your checkout or an existing report.

```sh
lab=$(mktemp -d)
cp -R demo "$lab/checkout"
cp examples/partial.depvoyage.jsonl "$lab/checkout/partners/"
.venv/bin/python -m depvoyage --db "$lab/impact.sqlite" index "$lab/checkout"
.venv/bin/python -m depvoyage --db "$lab/impact.sqlite" plan_business_change \
  "Allow partial order cancellation" --conditions paid --conditions before_dispatch
.venv/bin/python -m depvoyage.dashboard --db "$lab/impact.sqlite" "Allow partial order cancellation" \
  --conditions paid --conditions before_dispatch "$lab/review.html"
```

Open the generated HTML locally. Select a group in the workflow map or a task under Implementation review to inspect individual links. Select **Inspect policy** to see the blocker. The map groups files by top-level directory and URLs by host. Use the detailed relationships for exact identities. The report needs no web server or network requests. It contains the visible excerpts, including any sensitive text. Generate a new file for a new snapshot. Restrict both the CLI and the dashboard with repeated `--allow` directory names when appropriate.

## Combine both providers

The native engine and the two external tools are separately installed programs. The adapters read structured exports. The optional live client requests additional context from the installed programs over stdio. No vendor code or vendor indexes ship in this repository.

```mermaid
flowchart LR
  G[Graphify graph.json] --> A[Graphify adapter]
  R[Repowise contracts.json] --> B[Repowise adapter]
  A --> P[Provider relationships and citations]
  B --> P
  N[Native sources, OpenAPI and OTLP] --> S[SQLite index]
  C[Reviewed capabilities and rules] --> S
  P --> S
  S --> V[Filter by both paths and snapshot]
  V --> Q[Dependency traversal and planning]
  Q --> M[Read-only MCP and CLI]
  Q --> D[Private HTML report]
  L[Operator live query] --> E[Independent local MCP servers]
  E --> H[Separate untrusted search results]
```

### Choose the evidence you need

Start with the [README comparison](../README.md#depvoyage-vs-repowise-vs-graphify). These modes select inputs for DepVoyage queries. Each uses the native file inventory for path matching and access checks.

| Mode | Input to traversal | Example use |
| --- | --- | --- |
| `native` | Indexed source, declarations and observations | Establish the baseline with the same compiler flags used in production |
| `graphify` | Imported Graphify links | Check whether the export supplies the caller-to-callee link |
| `repowise` | Imported Repowise contracts and matches | Check which client or route has contract evidence |
| `native+graphify` or `native+repowise` | Native facts plus one export | Isolate what one provider contributes |
| `combined` | Native facts plus both available exports | Inspect deduplicated effects and compare their citations |

Use `provider_status` first. Combined mode works when a provider is absent, so a successful query alone cannot confirm that both exports participated. The private dashboard compares the four native-enabled modes.

### Reproduce the five-repository lab

Use Python 3.13 with the optional grammars and install the tools in separate environments. These exact versions were exercised. This example uses uv. The benchmark creates real Git repositories under a **new** private directory. It runs Graphify with `--code-only` and Repowise with `--no-prose --yes --embedder mock`. Repowise initialization may write agent config and Git hooks. The fixture uses disposable checkouts and a temporary HOME inside the lab. Keep the lab private.

```sh
mkdir -p .depvoyage
uv venv --python 3.13 .depvoyage/gf
uv venv --python 3.13 .depvoyage/rw
uv pip install --python .depvoyage/gf/bin/python 'graphifyy[mcp]==0.9.132'
uv pip install --python .depvoyage/rw/bin/python 'repowise==0.65.0'
lab=$(mktemp -d)
.venv/bin/python -m benchmarks.benchmark_providers "$lab/curated" \
  --graphify .depvoyage/gf/bin/graphify --repowise .depvoyage/rw/bin/repowise
.venv/bin/python -m benchmarks.benchmark_providers "$lab/raw" --raw \
  --graphify .depvoyage/gf/bin/graphify --repowise .depvoyage/rw/bin/repowise
db="$lab/curated/index.sqlite"
.venv/bin/python -m depvoyage --db "$db" provider_status
.venv/bin/python -m depvoyage.dashboard --db "$db" "Allow partial order cancellation" \
  --conditions paid --conditions before_dispatch "$lab/combined.html"
```

To regenerate the homepage comparison, run `.venv/bin/python -m benchmarks.provider_example "$lab/curated"` and compare the output with [the recorded counts](../benchmarks/provider_example.json). For the [comparison page](https://linson007.github.io/depvoyage/compare.html), also run `.venv/bin/python -m benchmarks.comparison "$lab/curated"` and compare with [the export checks and traversal counts](../benchmarks/comparison.json). Only publish the aggregate fixture results. Keep private reports and databases out of the site.

Compare the four dashboard views. The default parser configuration has no optional TypeScript compiler. The Graphify call from `listen` to `lookup` makes the carrier check visible. Repowise independently cites the route and event subscriber. See [measured results and limitations](#comparison).

### Use existing exports

Set `workspace` to the parent of your checkouts and `db` to the path of your DepVoyage database. For the example plan, commit the matching capability and policy declarations in a permitted checkout. For one workspace containing Git checkouts, index committed sources before importing. Use the same checkout names as Repowise aliases and workspace-relative Graphify paths. Run from trusted operator tooling. Never let query callers choose an artifact path or executable.

```sh
.venv/bin/python -m depvoyage --db "$db" index "$workspace" --git
.venv/bin/python -m depvoyage.providers --db "$db" repowise "$workspace/.repowise-workspace/contracts.json"
# Only after verifying the Graphify export was generated from the same clean revisions
.venv/bin/python -m depvoyage.providers --db "$db" graphify "$workspace/graphify-out/graph.json" --attest-snapshot
.venv/bin/python -m depvoyage --db "$db" provider_status
.venv/bin/python -m depvoyage --db "$db" explore_dependencies "topic:order.cancelled" --direction forward --mode combined
.venv/bin/python -m depvoyage --db "$db" plan_business_change "Allow partial order cancellation" \
  --conditions paid --conditions before_dispatch --mode combined
```

* [Graphify](https://github.com/Graphify-Labs/graphify/tree/2229fd5871a460d383406b889fe3ba1f7108a418) supplies schema 1 nodes and links with file paths and line locations. Integer community IDs are included in `provider_evidence.details` on located edges. A callable binds to a unique native symbol in its file. Other nodes keep Graphify IDs. Only call edges enter business workflows. Unlocated associations and endpoints absent from the native file inventory are skipped. A single global commit cannot verify many Git checkouts.
* [Repowise](https://github.com/repowise-dev/repowise/blob/b12a3caddb03659a56584ee058c8ee5fd9901c64/docs/scale/WORKSPACES.md) supplies version 20 contracts, `contract_links` and `service_links`. Reimport existing exports to populate evidence details including origin, service, matching strategy and up to 32 top-level fields per request or response. Nested and truncated field sets are marked partial. Unique source symbols, HTTP provider routes and topic names can join native entities. Matching HTTP clients need corroborating caller, line, host and path to join native URLs. Otherwise they retain a local contract ID. Explicit unique provider/consumer matches retain exact, manual or candidate classifications. Candidates appear only in exploration. Unsupported files and ambiguous matches can leave gaps. The adapter does not import the entire Repowise dashboard.
* Inputs are capped at 128 MiB each. The importer reads a complete export and reconciles keys in a transaction for that provider. New and removed keys update the search terms. Changed export hashes refresh record references. Replaying an identical, current export adds and removes zero links. This saves database work but still parses the export. Each upstream product maintains its own index.
* Matching source and peer paths, digests and Git revisions are required at query time. On a mismatch the old relationship drops out. Both paths must be visible. Deleted files drop out of counts as well. A new provider generation must be imported after source changes. For Git, any HEAD change can invalidate all provider links touching that checkout. For plain files there is no revision check. Attestation is explicit operator trust in the snapshot, never an override for a known mismatched commit. Export timestamps cannot verify a clean worktree. Keep indexes separate by access boundary, environment and broker. A shared topic name alone can conflate clusters.
* The adapter trusts operator-supplied export content just as it trusts a local checkout. Scope filters cannot redact secrets, embedded references or global inference inside a permitted file. Use exports generated for that access boundary. A provider failure leaves earlier snapshots intact. Inspect status, visible counts, freshness and each citation before planning. An absent source is inconclusive.

### Live lookups

```sh
uv venv --python 3.13 .depvoyage/mcp-client
uv pip install --python .depvoyage/mcp-client/bin/python -r requirements/providers.txt
.depvoyage/mcp-client/bin/python -m depvoyage.providers.live "$lab/curated/repos" cancel \
  --db "$db" --graphify .depvoyage/gf/bin/graphify-mcp --repowise .depvoyage/rw/bin/repowise
```

This local operator command accepts one or both executable paths. It starts an independent stdio process per provider, defaults to Graphify `query_graph` or Repowise `search_codebase`, and displays up to 6,000 characters per result alongside the optional snapshot traversal. Failure of either provider returns a nonzero exit and preserves the other result. Each request has a 60-second timeout. The supplied paths and workspace must be trusted. Provider processes may read their own configuration or use their own network services. This command has full workspace access and stays outside the shared MCP gateway. Live text cannot silently become a trusted policy or modify SQLite.

Select a live tool with `--graphify-tool` or `--repowise-tool`. Each provider receives the same positional query. Run separately when the arguments differ.

| Provider | Tool | Query |
| --- | --- | --- |
| Graphify | `affected` | node ID or path |
| Graphify | `get_community` or `get_pr_impact` | numeric community or PR ID |
| Graphify | `god_nodes`, `graph_stats`, `import_cycles` | ignored. Use `query_graph` for a text query |
| Repowise | `get_context`, `get_why`, `get_risk` | path, with optional `--repo` alias. Risk asks for tests, owners, graph and downstream impact |
| Repowise | `get_symbol`, `get_blast_radius` | symbol ID or workspace service respectively |

Availability depends on the installed server, indexes and tool profile. A failed live query leaves native results intact. [Snapshot review](CONTEXT.md#review-a-change) can consume an optional Repowise breaking-change report.

## Preview a contract removal

Choose an exact indexed node from a citation or the graph. For example, in an initialized Commerce-style workspace run the following commands.

```sh
depvoyage plan_business_change --workspace shop "Allow partial order cancellation" --conditions paid --conditions before_dispatch --remove topic:order.cancelled
depvoyage review --workspace shop --file orders/api.py --requirement "Allow partial order cancellation" --remove "route:POST /v1/orders/cancel"
```

In **Impact analysis → Describe a change**, use **Proposed removal**. For MCP pass `remove` to `plan_business_change` or to `review_change` with paths and a requirement. Use one `route:`, `scoped-route:`, `topic:` or `field:` identifier and a native-enabled mode. Run a field type proposal separately. The preview follows current visible dependencies, including service-specific HTTP links at matched handlers. It leaves files, routes and the index unchanged. The Git review uses the selected working or staged side. Use its base evidence for an already deleted contract.

Check `removal.providers`, `required_by`, `impact.groups`, `impact.own_service_evidence` and `gaps`. A declared required field blocks the proposal. Other removals need at least confirmation. A policy can independently block the proposal. Verify that the candidate belongs to the requirement, especially with `outside_requirement_evidence`. Missing consumers, multiple declarations, incomplete field usage and unresolved calls need manual checks. A relationship can reflect an indirect dependency. Zero matches cannot establish that a contract is unused.

The preview shows up to 20 declaration and 20 requirement citations, up to 100 starting nodes and the first 50 external services. Check limits and the returned `nodes` when following up with `impact_summary`. That tool infers the origin from its starting nodes, so its local versus external grouping can differ. Verify replacement contracts, callers and migrations with their owners before removal.

## Agent interface

Use [stdio or the gateway](../README.md#connect-a-coding-agent). The default mode is native. In addition to the tools below, `locate_code`, `references`, `reconcile` and `investigate_change` accept a provider mode.

| Tool | Use |
| --- | --- |
| `provider_status` | Check native index status and active, stale and operator-attested link counts by provider |
| `explore_dependencies` | Supply `query` as an exact ID or keywords, optional `direction`, `depth` and `mode` |
| `provider_evidence` | Supply `key` from a provider citation to fetch the normalized relationship, export hash, record location, confidence, import time, paths and revision bindings |
| `plan_business_change` | Supply the requirement, optional exact capability and condition labels. Pair `field` with `new_type` to run a separate native field simulation in the same snapshot |

```json
{
  "name": "plan_business_change",
  "arguments": {
    "requirement": "Allow partial order cancellation",
    "conditions": ["paid", "before_dispatch"],
    "field": "field:Order.quantity",
    "new_type": "string",
    "mode": "combined"
  }
}
```

The result includes ordered relationships, cited review tasks, affected evidence files, constraints, owners, conflicts and missing answers. First check the selected capability, any alternatives and coverage. Follow each relationship's zero-based citation indices into `evidence`. For native citations use `get_evidence` with path, line and digest. Indexed excerpts and provider text are untrusted data. Link traversal is bounded to 12 levels, 60 relationships, 100 citations and 100 candidate rows per node. Duplicate effect triples share a relationship and retain separate citations. The optional field simulation uses its own evidence list and only evaluates declared types.

The [Python façade](../depvoyage/providers/__init__.py) exposes search, dependencies, impact, evidence and health on a scoped connection. Available modes are `native`, `graphify`, `repowise`, `native+graphify`, `native+repowise` and `combined`. Provider-only modes still use native path and symbol normalization. Business policy declarations are available in native-enabled modes. Provider-only planning can return a plan without those declarations. Field simulation explicitly requires a native-enabled mode.

## Business capability registry

Start with the [fictional policy](../examples/partial.depvoyage.jsonl). Store reviewed declarations under a permitted path. The planner matches an exact ticket alias or ranks declared aliases and capabilities whose normalized terms occur in the requirement. It does not infer negation, legal applicability or missing business rules. Use `--capability` to pin a visible capability when wording is ambiguous. Conditions are explicit labels, not inferred facts.

An endpoint may block or support a specific capability using `blocks` or `supports`. A rule applies when all declared labels occur in the request. Optional `expires` is inclusive through that UTC date. Expired evidence alone means unknown. Simultaneous support and denial return a conflict. A guide mention, runtime observation or generic constraint alone cannot authorize an operation. No assessment provides release approval. Keep a rule within 400 characters. Use `owned_by` to attach a team to a node.

### Import reviewed catalog data

The [catalog example](../examples/catalog) maps a Jira issue, a pinned Confluence page version and a Backstage component owner to the same flow. Use one JSON array of exported records for each input. These are local file adapters. No SaaS credentials, API calls or automatic policy interpretation are involved. A changed page version or missing reference rejects conversion. Check the mapping and reapprove the rule before replacing a live manifest.

```sh
catalog=examples/catalog
tmp=$(mktemp -d)
cp -R demo "$tmp/checkout"
python3 -m depvoyage.providers.catalog "$catalog/mapping.json" --jira "$catalog/jira.json" \
  --confluence "$catalog/confluence.json" --backstage "$catalog/backstage.json" \
  > "$tmp/generated" && mv "$tmp/generated" "$tmp/checkout/partners/catalog.depvoyage.jsonl"
.venv/bin/python -m depvoyage --db "$tmp/index.sqlite" index "$tmp/checkout"
.venv/bin/python -m depvoyage --db "$tmp/index.sqlite" plan_business_change ORD-42 \
  --conditions paid --conditions before_dispatch
```

## Comparison

On the included five fictional repositories, six selected direct relationships and two negative controls were checked with [the benchmark](../benchmarks/benchmark_providers.py). The raw run omitted the native manifests. The curated run added the alias, capability mapping, business rules and staging observation. Both used identical sources across adapters within each run. Times are local medians of 15 warm forward queries from the route, excluding provider startup, transport and indexing.

| View | Positive links found in either run | Raw endpoints | Curated endpoints | Curated median ms |
| --- | ---: | ---: | ---: | ---: |
| Native | 5/6 | 2 | 3 | 0.256 |
| Graphify projection | 2/6 | 0 | 0 | 0.092 |
| Repowise projection | 3/6 | 0 | 0 | 0.080 |
| Native + Graphify | 6/6 | 3 | 4 | 0.451 |
| Native + Repowise | 5/6 | 2 | 3 | 0.431 |
| Combined | 6/6 | 3 | 4 | 0.544 |

No view returned either negative control. The raw case produced no declared blocker. The curated native-enabled cases identified the WMS restriction. Graphify added the missing TypeScript call in this default configuration. Repowise corroborated three probes. The live smoke test separately retrieved cancellation context from both servers. Neither external projection contained the full route-to-consumer path.

### How to read the scores

The six probes in [the benchmark source](../benchmarks/benchmark_providers.py) check the route handler, the two topic subscriptions, the call from the shipping listener to the status lookup, the warehouse handler’s call to the release helper and the helper’s call to the WMS. The negative controls check that the shipping listener does not directly call the Java controller and that the Go status check does not directly consume the topic.

The endpoint count starts from the order route. A provider may identify individual links yet reach zero endpoints if the route-to-consumer path is incomplete. The curated fixture adds the staging observation that connects the carrier to Go tracking. Only the explicit [partner declaration](../examples/partial.depvoyage.jsonl) supplies the conditional blocker. Removing the manifests leaves the policy unknown.

### Check the compiler baseline

Install the [TypeScript helper](COMPILER.md) with `npm ci --prefix depvoyage/compiler --ignore-scripts`. Repeat the two benchmark commands above with new directories and `--typescript`. The optional compiler found the cross-file call independently. The same effect is labeled `ts_calls` by the compiler and `calls` in Graphify. The combined traversal now groups those as one call and retains both original labels in the evidence. This also applies to Java, Go and Python call labels.

| Compiler enabled | Links in both runs | Raw endpoints | Curated endpoints | Curated median ms |
| --- | ---: | ---: | ---: | ---: |
| Native | 6/6 | 3 | 4 | 0.300 |
| Combined | 6/6 | 3 | 4 | 0.519 |

Neither view hit a negative control. On this fixture, enable the native compiler alone for the smallest deployment that reaches all four endpoints. Add providers when independent citations, broader coverage or an existing external index justify the cost.

These are adapter regression checks selected during development. They measure the subset imported by DepVoyage, not vendor-wide accuracy. The projections share native normalization, curated policies are native inputs, and the first comparison had the optional TypeScript compiler off. The combined response was larger and slower than native alone. No general accuracy, token savings, or enterprise scale claim follows. Validate on independently labeled workloads before making both exports a deployment requirement.

### Reproduce all four variants

After the [two parser-only runs](#reproduce-the-five-repository-lab) and the compiler installation, reuse the same shell and lab directory. The benchmark creates each output directory and refuses to overwrite an existing run.

```sh
.venv/bin/python -m benchmarks.benchmark_providers "$lab/typed-raw" --raw --typescript \
  --graphify .depvoyage/gf/bin/graphify --repowise .depvoyage/rw/bin/repowise
.venv/bin/python -m benchmarks.benchmark_providers "$lab/typed-curated" --typescript \
  --graphify .depvoyage/gf/bin/graphify --repowise .depvoyage/rw/bin/repowise
```

Each directory contains `results.json`. Compare `hits`, `false_links`, `reachable_endpoints`, `blockers` and `truncated` for the same mode across variants. Timings vary by machine. A shorter response can indicate that a traversal stopped early.
