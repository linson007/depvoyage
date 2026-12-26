# From source snapshots to agent answers

## The two paths through DepVoyage

```mermaid
flowchart TB
    subgraph Refresh
        Pins["Revision pins or Kubernetes deployments"] --> Git
        Git["Local Git commits"] --> Reader["Changed blobs"]
        Tree["Working files"] --> Reader2["File hashes"]
        Reader --> X["Source and contract extractors"]
        Reader2 --> X
        OTLP["OTLP export folder"] --> R["Filter by environment and age"]
        X --> W["SQLite transaction"]
        R --> W
    end
    W --> DB[("One index per access boundary")]
    Exports["Graphify graph.json and Repowise contracts.json"] --> P["Operator import"]
    P --> DB
    DB --> V["Scoped change plan"]
    V --> H["Private HTML snapshot"]
    subgraph Query
        Agent["Coding agent"] --> M["MCP stdio"]
        Agent --> HTTP["Streamable HTTP and bearer token"]
        HTTP --> G
        M -->|shared host| G["Gateway and policy"]
        M -->|private index| Q["Graph tools"]
        G --> Q
        CLI["Command line"] --> Q
        Web["Private local dashboard"] --> Q
        Web --> Jobs["Workspace refresh jobs"]
        Jobs --> Reader2
    end
    Q -->|read snapshot| DB
```

Use local working files for unfinished edits. Use Git mode for reproducible committed snapshots. The optional poller reads local Git revisions and telemetry exports. It can select revisions from [Kubernetes deployment metadata](CONTEXT.md#choose-the-right-revision). For shared access, configure the [HTTP resource server](../GATEWAY.md#streamable-http) or Unix gateway. Only separate operator commands can request [model grading](CONTEXT.md#filter-review-suggestions-in-shadow-mode).

## Managed workspaces and shared graphs

The [local dashboard](../depvoyage/web.py) and project commands use a private catalog to select a workspace. [Refresh jobs](../depvoyage/jobs.py) stage files from its active worktrees and commit updates together. Readers can keep using the previous snapshot during parsing. A [selective refresh](../README.md#refresh-individual-repositories) retains the other checkouts, including their recorded history. The standalone `index` command writes to its own database.

[Repository reports](../depvoyage/insights.py) derive health, architecture and Git activity from visible facts. [File impact](../depvoyage/impact.py) groups dependents and adds [test suggestions](../depvoyage/test_selection.py). Branch comparison builds two temporary indexes for one repository and leaves the active workspace unchanged.

In a [shared deployment](ENTERPRISE.md), CI publishes signed repository facts to the hub. Query hosts synchronize a local SQLite graph. The private dashboard can open the full graph read-only with `depvoyage web --graph PATH`. Use the gateway to enforce reader grants.

## Why an index is useful

Imagine 500 checkouts and 100 agent questions. A full search for each question repeatedly reads unrelated files. DepVoyage pays the parsing cost during refresh. A query reads SQLite terms, relationships and short evidence lines. Git mode checks each checkout's current commit and reads changed blobs. Directory discovery and Git invocations still cost time, even when no files change.

These tables illustrate how the index answers common questions.

| Table | Role | Example |
| --- | --- | --- |
| history | Recent commit IDs and times for indexed paths when available | Files frequently changed together |
| revisions | Last indexed commit for a checkout | orders/ → commit SHA |
| files | File digest and parse failure, if any | warehouse/release.py |
| edges | A directed fact and its source location | handler consumes topic |
| words | Terms used to discover starting nodes | cancellation → cancel |
| excerpts | Up to 400 characters from an evidence line | HTTP call at line 9 |
| bindings | Store typed facts used to join declarations, calls, routes, service ownership, deployment metadata and RPCs | imported function → named parameter |
| regions, flows | Group evidence by enclosing syntax and store bounded control and value flow | function → if block |
| incidents | Normalized runtime observations | trace span → service and revision |
| changes_at_head, file_stats | Changed paths at HEAD and per-file statistics | changed checkout file |
| concepts | Authorized label candidates and optional embeddings | order cancellation |
| call_gaps | Unresolved compiler calls and bounded location samples | external library call |
| chunks, code_search, code_trigrams | Optional source slices, full-text search and substring lookup | Up to 16 lines with a declaration header and optional region alignment |
| occurrences | Optional SCIP symbol locations bound to Git revisions | A Java interface implementation |
| spring_settings, spring_specs | Selected profile settings and generated API documents | A QA topic override and a pinned OpenAPI spec |
| provider_links | Optional imported edges bound to both indexed files | Graphify caller and callee |
| provider_terms | Lookup terms for visible imported relationships | Repowise contract ID |
| metadata | Extraction format and parser availability | change triggers rebuild |

The graph joins independent facts through shared identifiers. For example, changing a topic in a properties file changes the path from publisher to subscriber without rewriting either source file. An exact name match can also join unrelated clusters. Keep different environments separate.

## One query, step by step

```mermaid
sequenceDiagram
    participant A as Agent
    participant G as Gateway
    participant Q as Graph tools
    participant D as SQLite
    A->>G: analyze_impact with intent
    G->>G: Resolve caller and load grants
    G->>Q: Restrict evidence by folder
    Q->>D: Find starting nodes and traverse links
    D-->>Q: Facts from one snapshot
    Q-->>G: Candidate paths and evidence references
    G->>G: Record tool outcome
    G-->>A: Bounded result
    A->>G: get_evidence with path, line and digest
    G->>G: Check grants again
    G->>D: Retrieve matching indexed line
    D-->>G: Excerpt or missing reference
    G-->>A: Untrusted text or error
```

An edge records the source expression. Traversal follows potential effects. For example, a consumer *consumes* a topic, so a forward search from that topic follows the edge in reverse. Configuration links work in either direction. A bounded search can stop before finding an alternate path.

## When to use provider evidence

`analyze_impact` and `find_path` use native facts. [Combined exploration and planning](PROVIDERS.md#agent-interface) also read current imported relationships from SQLite. An agent can inspect one normalized link through `provider_evidence`. An operator can separately [query the live provider servers](PROVIDERS.md#live-lookups). Their search results stay outside the policy registry.

Native refresh and each provider import are separate transactions. During an update, an agent may see new source facts before the corresponding provider export arrives. Check `provider_status` for active, stale and attested counts. Inspect both endpoint revisions with `provider_evidence`. A failed import preserves the previous provider generation.

## Failure and trust boundaries

- A Git read failure aborts the refresh. The previous committed snapshot remains available. A syntax error removes stale facts for that file and records an extraction error.
- A file digest prevents an old reference from silently returning a newer line. A result from an earlier query may still describe a previous revision.
- The shared gateway scopes evidence by originating folder. A permitted file can still mention a private system. Use separate databases where naming alone is sensitive. Anyone who can read SQLite directly can bypass the gateway.
- Treat every excerpt as untrusted data. Neither the indexer nor an agent should run instructions found in source text.
- Deployment, identity, and telemetry decisions belong to the operator. See [access controls](../GATEWAY.md) and [refresh options](../README.md#keep-the-index-current).

## Review evidence and dashboard reads

[Relation policies](../depvoyage/relations.py) describe traversal direction, provenance, contract changes and which joins need rebuilding. [Typed review results](../depvoyage/assessment.py) keep traversal, visible evidence limits, index time and selected-file checks separate. [Snapshot metadata](../depvoyage/evidence.py) identifies the visible generation. Paged queries can reject a continuation when that generation changes. The [PR command](ENTERPRISE.md#choose-pr-gate-checks) and [release gate](ENTERPRISE.md#enforce-the-release-policy) apply different decision rules to the evidence.

[Git review](SMALL_TEAM.md#review-git-edits) overlays selected Git or working files on a temporary copy of the workspace index. Indexed `review_change` reads the visible graph. Its compare mode uses a bounded [managed baseline](CONTEXT.md#focused-review-profile) in SQLite. The private dashboard keeps [saved drafts](SMALL_TEAM.md#compare-saved-reviews) separately in browser storage. Clearing those drafts leaves the managed baseline intact.

The private browser uses one serialized read-only SQLite connection for summary and inventory requests. Each request takes a new read transaction. A database identity change or a change to SQLite’s data version invalidates derived data. Ordinary connections compare the actual visible inputs, including ownership rules, test annotations and activity. Live Git status and maintenance findings are computed separately. The cache saves repeated work at the expense of memory and first-read latency. Stop readers and checkpoint the WAL before replacing a database file. Normal refresh uses transactions.

## Code map

| Workflow | Code |
| --- | --- |
| Index and refresh | [CLI and MCP dispatch](../depvoyage/engine.py), [background refresh jobs](../depvoyage/jobs.py), [staging and publication](../depvoyage/staging.py), [scheduled sync](../depvoyage/sync.py) |
| Select and read sources | [Folder selection](../depvoyage/folders.py), [Git worktrees](../depvoyage/worktrees.py), [Git snapshots](../depvoyage/git_sources.py), [workspace onboarding](../depvoyage/onboarding.py) |
| Extract and import facts | [Native extractors](../depvoyage/extractors.py), [language adapters](../depvoyage/languages.py), [provider adapters](../depvoyage/providers/) |
| Query and explore | [Graph and tool registry](../depvoyage/graph.py), [impact queries](../depvoyage/impact.py), [service declarations](../depvoyage/services.py), [architecture insights](../depvoyage/insights.py), [flow slices](../depvoyage/flow.py) |
| Plan and review changes | [Evidence and policy planning](../depvoyage/planning.py), [test selection](../depvoyage/test_selection.py), [reviews](../depvoyage/review.py), [change reports](../depvoyage/change_report.py), [pinned views](../depvoyage/views.py), [interface comparison](../depvoyage/compatibility.py) |
| Review files and requirements | [Git and indexed reviews](../depvoyage/change_review.py), [baseline and simulations](../depvoyage/review_service.py), [policy and test guidance](../depvoyage/review_guidance.py), [VS Code commands](../editors/vscode/extension.js) |
| Report in CI | [PR comparison](../depvoyage/pr_report.py), [gate checks and summaries](../depvoyage/ci_report.py), [optional delivery](../depvoyage/ci_publish.py) |
| Investigate incidents | [Normalize incident evidence](../depvoyage/incidents.py), [correlate previous failures](../depvoyage/correlation.py) |
| Serve dashboards | [Local dashboard server](../depvoyage/web.py), [dashboard queries](../depvoyage/dashboard_views.py), [inventory paging](../depvoyage/dashboard_browse.py), [draft editor](../depvoyage/web.review.js), [review history](../depvoyage/web.tasks.js), [offline report](../depvoyage/dashboard.py) |
| Operate shared deployments | [Hub ingest and replication](../depvoyage/hub.py), [scoped gateway](../depvoyage/gateway.py), [release governance](../depvoyage/governance.py), [shared review portal](../depvoyage/portal.py) |
