# Agent context for coding, review and incident analysis

Start with the native SQLite index. All examples work without Graphify or Repowise unless they explicitly select an export. Use separate private databases for independent source roots and deployment environments. Format 35 requires reindexing and rebuilding old replicas.

For a visual starting point, open [API & events](../README.md#browse-apis-and-events) in the private dashboard. Repository filters scope the source evidence, so filtering a topic to one checkout can hide publishers or consumers elsewhere. Use the full workspace and verify the indexed broker and environment when tracing a topic across services.

## Coverage by workflow

| Workflow | Independent DepVoyage capabilities | Optional evidence and limits |
| --- | --- | --- |
| Coding | Trigrams, regex, BM25, local embeddings, hybrid reranking, symbol lookup, one-hop references and bounded source reads | Graphify can add call edges and community context. Repowise can supply additional symbols, service links and contracts. Vector ranking still scans visible embeddings. |
| Precise Java navigation | Build-free syntax, optional javac analysis, SCIP definitions, references and implementations, exact or version-independent Maven matching | CI generates the SCIP index. A syntactic match or version-independent match needs confirmation. |
| PR review | Independent pinned snapshots, incremental refresh, changed contract facts, possible callers, per-rule approval thresholds and optional two-pass model grading | Repowise reports can add impacted consumers. External compatibility tools need trusted artifacts and service policy. |
| Incident analysis | Deployment pins, Spring and Kafka facts, declared catalog, timestamped observations and trace diagnosis | Provider citations can corroborate static paths. Actual incident labels, runtime identity and deployment annotations come from operators. |
| Serving and evaluation | Folder-scoped stdio or HTTP tools, historical PR pairs, incident replay, agent and outcome scoring | An external issuer supplies access tokens. Live provider queries run separately with operator permissions. Production A/B outcomes require a deployed pilot. |

The SQLite tools implement these workflows in the existing engine. Local queries need only SQLite. The [shared graph](ENTERPRISE.md) can use PostgreSQL for publication and SQLite on query hosts. Use [provider details](PROVIDERS.md) to check what each adapter imports and what it skips.

## Review changed files with an agent

Start with `index_status`. Find paths with `list_files` in full or compact mode, or `search_code` in the focused profile. Call `review_change` with `{"paths":["orders/api.py"],"requirement":"Allow partial order cancellation","conditions":["paid"]}`. Supply 1–100 paths or a requirement. A requirement alone uses visible mapped contract declarations to suggest paths and marks missing implementation evidence. Add `remove` with a requirement to [preview retiring a contract](PROVIDERS.md#preview-a-contract-removal). Use `impact.groups` for up to 200 services, inspect `gaps`, `policy.checks` and `next_steps`, then verify cited digests. Rules come from visible native declarations. The requirement is evaluated independently of file selection. Missing declarations leave uncertainty. The tool cannot inspect Git edits or run tests. For the same indexed result run `depvoyage review_change orders/api.py --workspace shop --requirement "Allow partial order cancellation" --conditions paid`. Use the [compact workflow](#compact-mcp-workflow) for paged impact queries.

### Focused review profile

Use `depvoyage connect --workspace shop --review-tools --print` for a new client. The eight tools are `index_status`, `search_code`, `review_change`, `explain_dependency`, `get_evidence`, `suggest_tests`, `check_policy` and `diagnose_incident`. Full discovery remains the default. Tool selection leaves workspace permissions unchanged.

Generate project guidance for this profile with `depvoyage connect --workspace shop --review-tools --instructions codex`. The command prints suggested instructions without editing files. Substitute `claude`, `cursor` or `copilot` as needed. Copilot is an instruction target only. For local focused clients, pass the exact `path`, `line` and `digest` from a search hit to `get_evidence`. If there is no fact excerpt, it can read that line from retained source within the visible scope. The fallback returns at most 400 characters and flags truncation. It never opens the checkout. Refresh a stale hit and inspect source retention if a line is unavailable.

```sh
depvoyage review_change --workspace shop --requirement "Allow partial order cancellation" --conditions paid --conditions before_dispatch
depvoyage review_change orders/api.py --workspace shop --analysis_mode compare
```

In `review_change`, `analysis_mode` defaults to `before` for paths alone and `proposed` when a requirement is supplied. Both read the current index. A requirement triggers policy evaluation in any mode. Choose `compare` to add contract differences from the last managed refresh that touched files. Compare uses the prior generation for up to 100 touched files and 2,000 contract facts, reporting up to 200 changes. Check `uncompared_paths`. Standalone and scoped readers have no private baseline. No-op refreshes preserve it. An edit elsewhere replaces it. Prior removed callers have separate retention. Use [Git comparison](SMALL_TEAM.md#review-git-edits) for the exact proposed bytes.

`snapshot_info` records generation, UTC analysis and indexing times, up to 100 visible Git revisions, verification state, limitations and available baseline. Managed checkout commits are hints for filesystem snapshots. Missing revision data is explicit. Tiny `investigate_change` budgets can omit revisions and details. Request `index_status` separately. For any tool that accepts `offset` or `after`, copy the first `snapshot_info.generation` to `expected_generation` on each continuation. Restart from the first page on a mismatch. For legacy responses check each page and discard mixed generations.

Evidence quality uses **Compiler-resolved**, **Declared**, **Observed**, **Inferred**, **Unresolved** and **Stale**. Verify original provenance, unresolved targets, telemetry age and prior citations independently. `citations` and `own_citations` distinguish displayed and omitted edges. A complete search with no matches can still miss dynamic callers.

### Policy and test guidance

For a path review, inspect up to 50 `related_policies` for missing conditions and UTC expiry dates. Check `policy_limit` in `gaps` and `mapping_suggestions_truncated` for omitted results. A rule marked `conditions_met` still needs a matching business requirement and reachable endpoint for a decision. Verify `mapping_suggestions` against the cited contract before recording a capability. Use `warning_actions` to follow up on coverage flags. `suggest_tests` and `review_change` can return fixed runner commands from retained manifests. Review each manifest before running tests. To inspect the same suggestions from the CLI, substitute the saved workspace and selected file.

```sh
depvoyage suggest_tests orders/api.py --workspace shop
depvoyage check_policy "Allow partial order cancellation" --conditions paid --conditions before_dispatch --workspace shop
```

`suggest_tests` returns `test_commands` separately from test files. Check each command’s `directory` and manifest `path`. The [runner detection rules](SMALL_TEAM.md#draft-a-team-review) depend on retained source. `check_policy` uses native declarations. A missing policy or test command can reflect limited visibility.

### Proposal limits

For event renames, `details.subscriptions` reports up to 100 visible old subscriptions and checks the same file and consumer for a subscription to the replacement. Verify dynamic listeners and payloads separately. For upgrades, `details.version_comparison` compares literal version strings on the first declarations page. A text difference says nothing about version range satisfaction, installed versions or compatibility.

```sh
depvoyage simulate_proposal rename_event topic:order.cancelled --replacement topic:order.closed --workspace shop
depvoyage simulate_proposal remove topic:order.cancelled --workspace shop
```

Use exact visible graph identifiers. The full registry inspects old and new topics, declared type requirements for `change_return`, manifest ranges for `upgrade_library`, table references for `remove_column` and current component boundaries for `split_service`. Supply the proposed topic, type, version, column or destination in `replacement`. Inspect `gaps`. These are current dependency leads. Payload delivery, executable return compatibility, package resolution, column-level use and the topology after a split remain unverified.

### Compact MCP workflow

After [installing DepVoyage](../README.md#install-it-yourself), run `depvoyage workspaces list` and verify the root. Start a local MCP client with `depvoyage serve --workspace shop --compact` as its server command, replacing `shop` with your workspace. For a new client, try `depvoyage connect --workspace shop --compact --print`. Use **Integrations → Copy compact configuration** for a ready-made entry. Omit `--compact` for specialist tools such as `python_impact` and `find_path`. The compact option changes which tools the client can call. It leaves folder access unchanged.

| Step | MCP tool and example arguments | What to verify |
| --- | --- | --- |
| Check the snapshot | `index_status` with `{}` | Check refresh time, parse errors and visible revisions before interpreting results. |
| Find the files | `list_files` with `{"folder":"orders","query":"pricing"}` | Use returned paths relative to the workspace. Check ownership and `source_available`. |
| Identify tests | `list_files` with `{"status":"tests"}` | Check `test_reason` and any `test_methods`. Use `{"status":"test_support"}` to inspect [Java fixtures and other possible tests](../README.md#find-tests-in-a-spring-java-project). |
| Follow a declaration | `list_symbols` with `{"path":"orders/src/pricing.py"}` | Pass a candidate node to `expand_node` and verify the caller. |
| Review the change | `impact_summary` with `{"paths":["orders/api.py","orders/src/pricing.py"],"group_by":"team"}` | Separate `changed_owners` from downstream `groups`. Inspect `own_service_evidence` and suggested `tests`. |
| Verify a citation | `file_at` with the returned `path`, its `digest` as `revision_id`, and the cited `line` | If the digest changed, repeat the lookup. Source must have been retained. |
| Explain the wider system | `workspace_report` with `{"section":"guide"}` | Check the guide against the indexed services and follow pagination for larger workspaces. |

Use exactly one starting input for `impact_summary`. For a file set, pass up to 100 paths in one array or [repeat the CLI flag](../README.md#review-files-before-changing-them). Duplicates count once. Inspect `unknown_paths` and `search_incomplete` even when results are present. Missing and inaccessible paths look alike. Follow `next_offset` for more groups. A complete traversal covers only visible indexed links. Check `analysis.evidence`, `warnings`, `compiler_gaps`, `enabled_compilers`, `indexed_at` and `working_tree` separately. Even a parse error under `elsewhere` can hide a consumer. No compiler diagnostics can also mean no compiler was enabled. An MCP read never compares source on disk. Check unresolved calls and run the relevant tests before merging.

For deleted files, check [previous callers](SMALL_TEAM.md#draft-a-team-review) in a managed workspace. To verify the full revisions, use [Compare branches](../README.md#review-a-repository-or-a-small-workspace) or the pinned snapshots below. The current graph alone can omit a removed handler.

## Choose the right revision

For a single checkout, prepare a base view, then a separate PR view. Supply full commit IDs as environment variables and the checkout path as `REPO`.

```sh
work=$(mktemp -d)
python3 -m depvoyage --db "$work/base.sqlite" index "$REPO" --git --revision "$BASE_SHA" --code
python3 -m depvoyage --db "$work/pr.sqlite" index "$REPO" --git --revision "$PR_SHA" --code --base "$work/base.sqlite"
python3 -m depvoyage --db "$work/pr.sqlite" index_status
python3 -m depvoyage.review "$work/base.sqlite" "$work/pr.sqlite"
```

The operator selects the database at server startup. `--base` seeds a consistent SQLite snapshot into a private directory, applies the normal incremental Git refresh and publishes a new file. Check `snapshot_method` for macOS `clonefile`, Linux `reflink` via GNU cp, or SQLite `backup`. Clones share unchanged filesystem blocks across independent files on a compatible volume. WAL databases use backup. Budget for a full second copy and subsequent page writes. Pass `--require-clone` to reject fallback. The base remains queryable. A failed transaction leaves no published PR copy. Check parse errors even after a successful command. Preserve compiler, profile, source and semantic flags across refreshes. Compiler units may reread unchanged files to repair incoming references. Changing extractor configuration can cause a full rebuild. Generated observations are cleared by plain Git indexing. A provider link with an outdated revision is excluded.

For incident response, take the full deployed SHA of **every** checkout from the release manifest. For example, with a directory containing only `orders` and `shipping` checkouts, use the following command.

```sh
python3 -m depvoyage.sync "$CHECKOUTS" --db "$work/deployed.sqlite" --once \
  --revision "orders=$ORDERS_SHA" --revision "shipping=$SHIPPING_SHA" \
  --incidents "$INCIDENT_EXPORTS" --environment staging --code
python3 -m depvoyage --db "$work/deployed.sqlite" index_status
python3 -m depvoyage --db "$work/deployed.sqlite" diagnose_incident "$TRACE_ID" staging
```

For Kubernetes, replace the revision arguments with `--kube-context production-readonly --namespace staging` or `--deployments deployments.json --namespace staging`. The latter takes a complete `kubectl get deployments -n staging -o json` export. Without `--once` sync checks again each interval. In each Deployment's pod template annotations set `depvoyage.io/checkout` to the checkout name (or `.` for one repository) and `depvoyage.io/revision` to the full Git SHA. A full SHA in the template label `app.kubernetes.io/version` is also accepted. Use a trusted kubeconfig with list-only access. Unannotated workloads are ignored. Conflicting pins, partial rollouts and missing local Git objects abort the refresh. Monitor the last successful refresh because the previous view can remain available.

Missing or duplicate explicit pins fail. An unpinned refresh follows HEAD. The indexer reads Git objects locally without changing the working tree. Deployment discovery does not establish which revision actually ran. Check the release manifest, timestamps and environment. Use separate views for a rolling deployment with multiple active revisions. For local edits use a separate filesystem index without `--git`.

### Named views and rolling deployments

Keep a private operator-owned JSON catalog next to the snapshot files. Each entry names a separate Git index and lists **every** checkout prefix and full commit. For a single checkout the prefix is the empty string. Replace the sample pins with the exact values from `index_status`.

```json
{
  "blue": {"db":"blue.sqlite","environment":"prod","services":{"orders":"orders/"},"pins":{"orders/":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}},
  "green": {"db":"green.sqlite","environment":"prod","services":{"orders":"orders/"},"pins":{"orders/":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"}}
}
```

```sh
python3 -m depvoyage --views views.json --view blue index_status
python3 -m depvoyage --views views.json --view green --allow orders serve
python3 -m depvoyage --views views.json --trace-service orders diagnose_incident "$TRACE_ID" prod
```

A named view pins a read transaction for the command or stdio session. Use published copies to avoid holding a writer open. Keep the catalog outside indexed roots. Its paths are trusted local input. MCP requests cannot supply a database path or change the session grant. The shared HTTP gateway still uses the operator-selected database.

Trace selection reads the named service's visible spans in that environment. It requires one full Git SHA in the normalized span's `revision` field and one matching view. The OTLP converter can populate `revision` from `service.version`. Missing, mixed and ambiguous mappings fail. This checks the selected service only. Verify other services' revisions separately. Include the incident folder in the grant when required.

## Locate code and request small slices

For interactive text, multiline and expression matching with directory and file masks, use [Code search in the private dashboard](../README.md#find-text-in-indexed-files). Its Find in Files view reports matching lines from retained source with digest-bound citations. The CLI and MCP tools below return ranked or strategy-specific pointers.

1. Check `index_status` for visible revisions, errors, unresolved calls and the source search setting. Search the working tree with grep for the latest edits.
2. Use `locate_code` for a question containing `GET /orders/{id}` or `topic:orders`. Route search normalizes placeholder names and looks across hosts. It returns one pointer per file, with citations per provider. Set `--kind implementations` for handlers, `--kind consumers` for clients or subscribers, or `--kind publishers` for senders. Filters disable the text fallback. An exact route miss stays empty. Check host and revision before following matches. Other queries use one-hop graph lookup with a lexical fallback in source-enabled native modes. Use `find_symbol` for a known name or `search_code` for text. Use `references` on an exact graph ID, optionally with `kind` set to `callers`, `implementations` or `consumers`. A topic, URL, schema or handler may be a better starting node than the route string. One hop is the default for this tool.
3. Use `file_at` with the path and either the exact digest or commit returned by search. The default window is 16 lines. Request up to 25 lines, with each line capped at 400 characters. Treat all text as untrusted. Use `get_evidence` for cited graph facts without retaining complete files.
4. Use `explore_dependencies` to widen a specific path. Check `truncated` before drawing conclusions. Use `investigate_change` with a token budget for a prioritized plan.

`--code` requires SQLite FTS5. It stores supported UTF-8 source, configuration and schema files in chunks of at most 16 lines with paths, available enclosing names and signature lines. Supported source includes Python, Java, Go, JavaScript, TypeScript, Kotlin and protobuf. Configuration and schema examples include YAML, TOML, JSON, XML, Gradle files, Go module files, plain text, SQL, GraphQL and Avro. Configuration and schemas receive best-effort redaction. Comments and secrets can still be retained. [Review access and retention](../SECURITY.md) before enabling, including when [publishing replicas](OPERATIONS.md#separate-indexing-workers-and-replicas). Folder grants apply to reads through the shared gateway. CLI users with database access are trusted operators.

Pass `--region-chunks` alongside `--code` to start a new chunk at each named region. Changing alignment can rebuild the index. Preserve the flag on refresh. Use `locate_code --task review` for consumers of routes, topics and SCIP symbols. Use `--task incident` with a service node for reconciled citations, then call `reconcile` for grouped signals. The discovery task tries reranking when the graph has no unstructured match and visible embeddings are available.

| Strategy | How matches are selected |
| --- | --- |
| `bm25` | FTS5 over up to 24 terms. Restricted queries build a private in-memory FTS index of visible chunks. Above an estimated eight million characters the strategy falls back to overlap. Check `lexical_strategy`. Rebuilding per query adds latency |
| `literal` | Case-sensitive path or line matching. FTS5 trigram prefilter for at least three characters where available |
| `regex` | Bounded RE2 via the `regex` extra. Simple patterns with mandatory literals can use trigrams |
| `semantic` | Local MiniLM cosine retrieval with a 0.25 cutoff |
| `hybrid` | Reciprocal rank fusion of lexical and semantic candidates, capped at 500 per list |
| `rerank` | Hybrid search with an exact phrase and term coverage bonus on the first 50 visible chunks |

Search returns pointers. A line can indicate a chunk start when only the header or embedding matched. Short literals, complex regex patterns and vector search use linear scans. On older SQLite installations without the trigram tokenizer, all substring searches scan. `semantic`, `hybrid` and `rerank` all require `--code --semantic` at indexing time and the same [local MiniLM setup](DISCOVERY.md) for queries. Reranking uses fixed weights on the hybrid results. Measure latency on your own corpus before sharing a large index.

## Java and contract evidence

Use the optional [Java compiler](COMPILER.md) for local resolution and the syntax extractors when a build is unavailable. Run [scip-java](https://scip-code.github.io/scip-java/docs/getting-started.html) in isolated trusted CI at the pinned revision, for example `scip-java index --build-tool maven --output index.scip`. This executes build logic. Keep credentials and untrusted PR builds isolated. Install the `scip` extra to import the binary file directly. CI can also supply decoded SCIP JSON with `documents[].relativePath`, `occurrences[].range`, `symbol` and `symbolRoles`. Run the import from a trusted job immediately after indexing. Each import merges distinct occurrences for the same revision, including overlapping files. Use `--replace` for a corrected export to replace paths with usable occurrences. An export without any matching usable occurrences fails without changing existing records.

```sh
python3 -m depvoyage.java_context --db "$work/deployed.sqlite" --prefix orders/ --commit "$ORDERS_SHA" orders.scip
python3 -m depvoyage --db "$work/deployed.sqlite" symbol_occurrences "$GLOBAL_SYMBOL"
```

Omit the prefix for a single checkout. The importer checks the operator-supplied revision against the index. CI must attest the artifact origin. The native index never runs the application or Maven. It skips local symbols and unsupported paths. Query the exact global symbol, including its package version. Changing the repository revision removes its occurrences. A literal Maven group and artifact also form a version-independent package node. Inspect `requests_version` and `provides_version` separately before assuming DTO compatibility. Use `find_symbol` to discover global definitions. For a Maven symbol, `symbol_occurrences --versions all` also finds candidates matching the same package and descriptor in other versions. Review the actual symbol and `exact` flag. Definitions, references and implementation relationships cannot prove runtime dispatch.

For Spring, use `--spring-profile qa` to select `application-qa.yml`, `application-qa.yaml`, `application-qa.properties` and include a matching YAML document selected by `spring.config.activate.on-profile` or scalar `spring.profiles`. Later selected scalar keys replace earlier ones in the same file. Selected profile files override defaults in the same directory by key. Properties win over YAML at equal priority. Configurations using external imports, lists or multiple simultaneous profiles require manual verification. Deployment overrides, placeholder expressions and complex selectors can leave missing or misleading edges. Check the cited source line and application configuration.

### Check observation freshness

```sh
depvoyage reconcile service:orders --workspace shop --environment staging --max_age_seconds 3600
depvoyage reconcile service:orders --workspace shop --environment staging --max_age_seconds 3600 --as_of 2026-09-21T14:15:00Z
```

Supply both the environment and a maximum age of 1–31,536,000 seconds. The optional reference time requires a UTC offset. It defaults to the current UTC time. Without these options the result retains its original shape. For incident follow-up, [use the candidate span time](INVESTIGATION.md#guided-investigation) and a threshold based on the expected observation frequency.

Inspect `window.counts` and each pair's `observation`. An age equal to the threshold is `current`. Older evidence is `stale`, timestamps after the reference are `future`, and an environment with no visible observation for that pair is `unseen`. Check `observed_only` for traffic lacking a matched static or declared link. The tool compares the latest visible timestamp with the reference. It cannot reconstruct a past deployment or select a previously overwritten observation. Check `truncated` and the citations. The environment selects the clock comparison only. Evidence from other visible environments stays in the result and existing folder grants still apply.

For each directed interface, `reconcile` shows the available sources, signal kinds, missing categories and latest observation in each environment. Add a reviewed declaration to a `.depvoyage.jsonl` file using the same identifiers as the static and observed facts.

```json
{"source":"python:a/app.py.run","relation":"declared_call","method":"GET","target":"url:https://test.example/check"}
```

Inspect citations for HTTP verbs, topic identity and time range. HTTP grouping uses caller, host including explicit port, normalized path and method. Scheme is omitted. Missing methods form a separate group. OTLP client spans can supply `http.request.method` or `http.method`. A concrete observation joins exactly one visible template with the same caller, verb, host and segment count. Only a complete placeholder segment matches a nonempty value. Exact pairs take priority. Ambiguous or truncated results stay separate. Check `route_match` and the original citations. For `service:NAME`, a module with a single resolved Spring application name under `src/main/resources` associates its visible Java clients with that service. Multiple modules can resolve to the same name. Inferred client evidence remains labeled. Other interfaces use exact node IDs. An unseen path can still be active. A declared-only path requires verification. `references` and `reconcile` default to native. Use `--mode combined` after [importing optional exports](PROVIDERS.md). Both work without either provider. Live provider lookups stay outside shared MCP and cannot establish policy.

SCIP lookup returns `scip:<global symbol>` nodes. File references point from `scip-file:<path>` to the symbol. Definition and implementation edges point back to files. With the Java grammar and retained source, reimport the export to derive direct method invocation edges. The importer checks both positions against syntax, skips ambiguous coordinates, non-ASCII prefixes and lambda bodies, and invalidates derived edges with occurrences. Version-independent Maven matches remain candidates. Access checks apply to each cited file.

## Review a change

Use `--guards` when both snapshots retain source. The `changed_guard` category flags an operator change between two otherwise matching simple, unique single-line comparisons at parsed control-flow starts. Check both `base_line` and `line`. Compound expressions, moved files and changes to operands can be missed. A finding does not independently fail the compatibility gate.

When using `--grader`, pass `--pr "$GITHUB_EVENT_PATH"` for a PR event or a local PR JSON export. Include expanded issue objects in a top-level `tickets` array. Title, body, description and textual `acceptance_criteria` replace the configured intent. Inputs over 16,000 characters are rejected. Accepted PR and ticket text goes to both configured model calls even if source sharing is off. Check disclosure permissions. No ticket URLs are fetched.


`python3 -m depvoyage.review BASE.sqlite HEAD.sqlite` compares file digests and extracted facts using matching extractor settings. It reports removed handlers, operations, fields, subscriptions, publishers, RPCs and Avro records, new requirements and blocks, and changed field types. File moves can produce removal candidates. Parse failures are listed separately. A candidate can cite a deleted line in the base. For removed routes, operations and direct topics, `head_context` links the zero-based candidate position to possible callers or replacement definitions. Inspect host and broker before assuming impact. The output is for shadow review and never posts a comment.

- Use `--repowise report.json` for the workspace breaking-change report. This shows reported downstream exposure for changed provider files. Verify the report came from this comparison since its path match alone cannot prove freshness.
- Use `--checks checks.json` for an array of CI results. Each entry needs `tool` (`oasdiff` or `schema_registry`), `path`, `base_digest`, `head_digest` and boolean `compatible`. Use the SHA-256 digests of the indexed bytes and null for an absent side. Changed OpenAPI, Avro and proto files without the corresponding check appear under `missing_compatibility_checks`. CI must generate specifications and run the checks against its actual compatibility policy.
- For independent grading, pass `--policy policy.json` with a `rules` object keyed by category and a `grades` array. Each rule has a numeric `minimum` from zero to one and optional `suppress`. Each grade has a complete copied `candidate`, `verdict` and numeric `score`. Only exact candidates graded `verified` above or at the category threshold appear under `verified`. Missing approvals stay out. The full candidate list remains available for audit. The manual filter is deterministic.

### Run compatibility checks in CI

Index committed `openapi.json`, `openapi.yaml` or `openapi.yml` on each side. For generated specs, configure the [Springdoc Maven plugin](https://github.com/springdoc/springdoc-openapi-maven-plugin) with `failOnError` enabled. Run the following in a disposable, trusted CI checkout for each revision. Maven can start the service. Use isolated credentials and configure the plugin to write `target/openapi.json`.

```sh
set -eu
test "$(git rev-parse HEAD)" = "$COMMIT"
mvn clean verify -DskipTests
test -s target/openapi.json
python3 -m depvoyage.springdoc --service orders --commit "$COMMIT" target/openapi.json > "$BUNDLE"
```

Add `--springdoc "$BUNDLE"` to Git indexing or sync with language dependencies installed. For multiple repositories use `--prefix orders/` during packaging and concatenate the arrays into one JSON array. Each entry must have a unique service within its checkout and match the indexed revision. Each generated document is retained as normalized JSON at `[prefix]@springdoc/SERVICE/openapi.json`. It is available for extraction and digest-checked comparison. Omitting the bundle removes prior generated specs on the next index. Trust artifact provenance separately. Do not commit build output.

Use independently generated `--checks` for other CI workflows with indexed contracts. The following opt-in command uses pinned Git or generated bytes and checks their digests before running a trusted oasdiff executable or sending a schema to an approved endpoint.

```sh
python3 -m depvoyage.review "$work/base.sqlite" "$work/pr.sqlite" --gate \
  --checkouts "$REPO" --oasdiff "$OASDIFF" --registry "$REGISTRY" --subjects "$SUBJECTS"
```

Either live integration works alone. The subjects file maps exact indexed paths to allowed subjects, for example `{"events/order.avsc":"orders-value"}`. The [Schema Registry compatibility API](https://docs.confluent.io/platform/current/schema-registry/develop/api.html) receives only the proposed Avro or protobuf schema and subject. Set the full authorization value in `DEPVOYAGE_REGISTRY_AUTHORIZATION` when required. Check the actual registry policy and use self-contained schemas. There is no registration. Supply separate CI verdicts for external references or missing sides. Gate exit 1 indicates incompatible changes. Exit 2 indicates missing checks, operational errors or a new or changed file that failed to parse. Existing failures remain visible in `parse_errors`. A failed registry request leaves that path unchecked and appears in `check_errors`. Other checks continue. Native review includes relative and absent OpenAPI servers, package-free RPCs and simple Proto fields and bounded Avro unions, maps and arrays. A field name can survive even when its type cannot be summarized. Changes to defaults, logical types and nested record definitions still need compatibility checks. Inspect candidates separately. Passing the gate says nothing about unsupported contract formats.

### Filter review suggestions in shadow mode

Use `--grader grader.json` in place of `--policy`. Configure an approved OpenAI-compatible chat endpoint and optionally set `DEPVOYAGE_MODEL_TOKEN`. A minimal example follows.

```json
{"endpoint":"http://127.0.0.1:8178/v1","draft_model":"writer","grader_model":"grader","intent":"Keep the legacy purchase API working","include_source":false,"rules":{"removed_route":{"minimum":0.9},"removed_route:.java":{"minimum":0.95}},"limit":10}
```

Only configured categories are sent. The draft and verification use separate calls. Set `include_neighbors` true to share the matching head context with both calls. Failed responses abstain. Inspect `shadow` for skips and grades and `suggestions` for filtered drafts. A grade is a model opinion. Review the evidence before acting. Exact duplicates are removed within a file and category. Set `similarity` to a cosine threshold for optional local semantic deduplication. With `--feedback feedback.json`, provide an array such as `[{"id":"pr42-comment1","rule":"removed_route:.java","useful":false}]`. Last label per ID and rule wins. Defaults suppress rules below 50% usefulness after ten distinct votes. Set `min_useful` and `min_votes` in the configuration. Collect labels independently. No comments are posted.

## Evaluate retrieval and outcomes

To replay retrieval on the bundled fictional example, run the following from the repository root.

```sh
work=$(mktemp -d)
python3 -m depvoyage --db "$work/search.sqlite" index example --code
python3 -m benchmarks.benchmark_context benchmarks/context_example.json --db "$work/search.sqlite"
```

The default replay compares literal substring scans, BM25 and one-hop native graph evidence. Repeat `--strategy` to select the alternatives. With local embeddings configured, add `--semantic` to indexing and include `--strategy semantic --strategy hybrid` in the replay. Use `--strategy combined` after verifying imported links in `provider_status`. The harness takes up to 25 source pointers or bounded one-hop citations, deduplicates paths and enclosing `path::function` names in result order, and counts truncated responses. Overloaded names and multiple chunks in a file can affect these scores. The fixture is a smoke test. A literal scan does not model an agent iterating on grep queries.

Run `python3 -m benchmarks.benchmark_context cases.json --k 5` on an array of labeled runs. For example, the following fictional row misses one of the two required files.

```json
[{"system":"native","task":"review","gold_files":["a","b"],"ranked_files":["a"],"gold_functions":["a.run"],"ranked_functions":["a.run"],"clean":false,"comments":[{"category":"removed_route","correct":true,"useful":true,"addressed":false,"outdated":false,"resolved":false}],"success":false,"tokens":1200,"latency_ms":300,"cost":0.01}]
```

A retrieval hit requires all gold locations within k. Include clean reviews with an empty comments array and quiet incident windows. Keep task, model, time budget and repository revisions fixed when comparing grep, BM25, embeddings, graph tools, combined providers and human controls. Use a time split, link historical fixes to introducing PRs via blame with manual verification, and label incidents independently. Review false alarms, cost and per-category outcomes before enabling a pilot. The scorer aggregates supplied labels. It cannot establish real developer usefulness or agent success without those runs.

## Serving and rollout

Use local stdio, the [Unix gateway or HTTP resource server](../GATEWAY.md) with [federated identity](IDENTITY.md). See [shadow evaluation](SHADOW.md) for the public Spring experiment, historical PR pairs and deployed incident replays. Before expanding to volunteers or a randomized pilot, apply the [readiness checklist](READINESS.md). Production authorization, latency, developer usefulness and incident accuracy need evidence from your own environment.
