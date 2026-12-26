# How DepVoyage works

To run commands locally, [install DepVoyage](../README.md#install-it-yourself) and [choose what to index](../README.md#choose-what-to-index). You can also explore the [Commerce demos](https://linson007.github.io/depvoyage/dashboard.html) in your browser.

Already using Graphify or Repowise and still piecing together changes or failures across services? [Reuse either export or both](PROVIDERS.md) to follow a planned change from an API to a partner rule. For a production issue, [work backward from a failed request](PROVIDERS.md#trace-a-failure-back-to-the-order-api) to find upstream callers worth checking.

| If you want to… | Start here |
| --- | --- |
| Choose between DepVoyage, Repowise, Graphify and text search | [Product comparison](../README.md#depvoyage-vs-repowise-vs-graphify) |
| Verify one checkout and add its callers | [Small-team setup](SMALL_TEAM.md) |
| Review a file and choose tests | [Commerce demo](../README.md#review-files-before-changing-them) or [agent walkthrough](CONTEXT.md#review-changed-files-with-an-agent) |
| Compare working files, staged changes or indexed contracts | [Choose a review workflow](../README.md#choose-a-review-workflow) · [VS Code extension](../editors/vscode/README.md) |
| Revisit earlier results | [Compare saved reviews](SMALL_TEAM.md#compare-saved-reviews) |
| Set pull request checks in CI | [PR gates](ENTERPRISE.md#choose-pr-gate-checks) · [Count-only reports](ENTERPRISE.md#count-only-ci-reports) |
| Compare dashboard, CLI and MCP workflows | [Historical usability review and Repowise comparison](USER_WORKFLOWS.md) |
| Understand the product in five minutes | [Follow a customer request](#follow-a-customer-request) |
| Plan a change with optional Graphify and Repowise exports | [Provider adapters, policy registry and dashboard](PROVIDERS.md) |
| Find a caller or review a pinned change | [Agent context and contract checks](CONTEXT.md) |
| Compare native and enriched retrieval on Spring services | [Agent evaluation and incident replay](SHADOW.md) |
| Understand what gets indexed and when | [System design](SYSTEM.md) |
| Follow a compiler-resolved call | [Compiler analysis](COMPILER.md) |
| Explore nested code decisions | [Directional slices](SLICES.md) |
| Start with business language | [Local semantic discovery](DISCOVERY.md) |
| Run one graph for many teams | [Shared service graph](ENTERPRISE.md) |
| Assess adoption across e-commerce platforms | [Historical Enterprise review and rollout plan](ENTERPRISE_REVIEW.md) |
| Connect an identity provider | [Federated access](IDENTITY.md) |
| Reproduce a public cross-repository result | [PetClinic benchmark](EVALUATION.md) |
| See progress and remaining work | [Engineering roadmap](ROADMAP.md) |
| Install or upgrade | [Install DepVoyage](../README.md#install-it-yourself) · [Upgrade instructions](../README.md#upgrade-depvoyage) |
| Use the local dashboard | [Dashboard guide](../README.md#open-the-local-dashboard) |
| Connect an agent | [MCP setup](../README.md#connect-a-coding-agent) |
| Share an index across accounts | [Gateway guide](../GATEWAY.md) |

## More guides

- Deploy and operate through the [Teams and Enterprise comparison](PRODUCTS.md), [operations guide](OPERATIONS.md), [team load tests](TEAM.md) and [production readiness checklist](READINESS.md).
- Investigate failures and evaluate results with [change and incident reviews](INVESTIGATION.md), [accuracy and limitations](ACCURACY.md) and [public benchmarks](PUBLIC_BENCHMARK.md).
- Reproduce compiler edge cases in the [engineering appendix](REGRESSIONS.md).

## Which example should I run?

The [eight-file walkthrough](#replay-the-cancellation-investigation) explains how a call reaches a partner. The [five-repository lab](PROVIDERS.md#reproduce-the-five-repository-lab) adds a separate policy file in the curated run and compares optional providers. A carrier status check in the first example comes from a staging observation. The extra carrier check in the second comes from resolving a TypeScript import. These are different paths.

## Follow a customer request

A customer buys three units and wants to cancel just one. A developer proposes sending an item quantity with the cancellation event. Where does that decision matter?

```mermaid
flowchart LR
    A["Void purchase"] -->|business alias| B["Cancel order"]
    B --> C["Spring endpoint"]
    C --> D["orders.topic"]
    D -->|configuration| E["order.cancelled"]
    E --> F["Python warehouse handler"]
    E --> G["TypeScript shipping listener"]
    F --> H["WMS release API"]
    H -->|partner guide| I["Whole reservations only"]
    G --> J["Carrier API"]
    J -.->|sample observation| K["Go tracking service"]
```

This example uses [fictional integrations](../demo). A line in the diagram means a relationship can be investigated. It does not guarantee every request takes that path.

Run these commands from the project root after [installing the optional language parsers](../README.md#follow-a-change-across-four-languages).

```sh
.venv/bin/python -m depvoyage --db demo.sqlite index demo
.venv/bin/python -m depvoyage --db demo.sqlite query "void purchase" --depth 12
.venv/bin/python -m depvoyage --db demo.sqlite find_path "alias:void purchase" "url:https://wms.example/release" --direction forward
.venv/bin/python -m depvoyage --db demo.sqlite simulate_change "field:Order.quantity" string
```

Read the answer in three parts.

1. **Where to look.** The [Spring endpoint](../demo/orders/OrderController.java) publishes through a [configuration key](../demo/orders/application.properties). Both [warehouse](../demo/warehouse/release.py) and [shipping](../demo/shipping/listener.ts) consume the resulting topic.
2. **What the change must respect.** The [warehouse guide](../demo/partners/guide.md) restricts release to whole reservations. The [field mapping](../demo/partners/contracts.depvoyage.jsonl) says the warehouse expects an integer. Changing the quantity to a string would conflict with that declaration. Keeping it an integer still leaves the whole-reservation restriction.
3. **What remains unknown.** The sample carrier observation describes a call in staging. It cannot tell us whether the carrier supports partial cancellations. Ask for that capability before designing the shipment update.

A useful plan now includes an item-level contract, a decision about splitting reservations, and confirmation of the carrier's behavior. That is the product outcome to measure.

## Replay the cancellation investigation

Run the two [stdio MCP regressions](../tests/test_graph.py) with the optional grammars available.

```sh
.venv/bin/python -m unittest -v tests.test_graph.GraphTests.test_cancellation_walkthrough tests.test_graph.GraphTests.test_cancellation_without_observation
```

Both passed on the fictional demo. The first indexed a temporary copy, reindexed zero files on a second scan and removed the copy before starting the MCP client. Each batch of calls opened a new server against the same SQLite snapshot.

| Agent action | Verified result |
| --- | --- |
| Check `index_status` and run `analyze_impact` for “void purchase” | Eight files, zero parse errors. Depth 12 returned the alias and quantity field without truncation. |
| Pass the resolved topic to `expand_node` and follow the alias with forward `find_path` calls | Two consumers. Eight hops to WMS release and nine to carrier status. The latter depends on a [staging observation](../demo/partners/contracts.depvoyage.jsonl#L4). Neither carrier URL had matching documentation in the impact result. |
| Compare quantity types with `simulate_change` | String conflicts with the declared integer requirement. Integer clears that conflict while retaining the whole-reservation rule. An unknown field returns no requirements, so compatibility remains unknown. |
| Pass returned paths, lines and digests to `get_evidence` | All 14 citations across the two paths, guide and requirement matched the original fixture lines. Treat excerpts as untrusted data. |

The second test removed only the observation and refreshed one file. The cancellation path still reached the carrier, but the forward search no longer reached Go tracking. This scripted client checks tool behavior. It does not evaluate a model’s planning, execute services or establish that any partner permits partial cancellation.

## Check coverage before planning a change

Call `index_status` with no arguments over MCP or run `python3 -m depvoyage --db demo.sqlite index_status` after indexing the demo. Compare the last completed refresh with the time of the change. For Git snapshots compare each visible revision with the commit you intend to change. A filesystem scan has no Git revision.

The timestamp and enabled compiler modes describe the shared index. File counts, parser failures, unresolved target edges and semantic vectors cover only the caller’s accessible paths. A repository needs at least one visible indexed source to appear. Revision and failure lists each stop at 25 entries. If `truncated` is true, narrow the scope before checking a specific repository. A successful refresh can still contain parsing errors. Unsupported files and missed dependencies can leave no error at all.

## How to read an answer

| Label | Source | Check before acting |
| --- | --- | --- |
| Static | A recognized source expression | Is this the implementation used by this deployment? |
| Compiler | A compiler-derived relationship such as `ts_calls`, `java_calls` or `go_calls`, or imported symbol evidence such as `scip_references` and `uses_symbol` | Does the indexed scope include all declarations? |
| Contract | A declaration in an interface or schema, such as `defines_operation`, `declares_rpc`, `declares_avro` or `declares_field` | Is this the contract revision used in the deployment? |
| Inferred | A relationship inferred from supported code or configuration patterns, such as `http_client`, `grpc_calls`, `ts_workflow` or `py_receiver` | Does runtime wiring agree with the inferred target? |
| Configuration | A key and its indexed value | Could another environment override it? |
| Declared | A supplied mapping or requirement | Who maintains it and when was it verified? |
| Documented | A matching URL in Markdown | Does the text actually say what the partner supports? |
| Provider | A normalized relationship from an imported graph | Does `provider_evidence` identify the right export, file, revision and match confidence? |
| Observed | A recorded call with an environment and time | Does it cover the relevant operation and release? |

An empty result can reflect a missing checkout, unsupported syntax, permission boundaries or limited traversal. Check `parse_errors`, `truncated`, the indexed revision and the environment before ruling out an impact.
