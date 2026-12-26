# Engineering roadmap

Version 1.1 introduces [snapshot-aware reviews](CONTEXT.md#review-changed-files-with-an-agent), opt-in [CI delivery](ENTERPRISE.md#publish-checks-and-merge-request-notes) and a [paired study protocol](READINESS.md#run-a-paired-historical-study). The next checks require independently labeled changes, representative workspaces and controlled deployments. Measure expensive advanced filters and cross-repository joins separately from default Files paging. Validate business mapping maintenance and proposal compatibility with owners before treating suggestions as enforcement rules.

The [Spring agent evaluation](SHADOW.md) compares file localization and token use across eight tool configurations. The [public project evaluation](PUBLIC_BENCHMARK.md) covers service wrappers, commerce calls, Kubernetes discovery, Java source sets and a two-process payment trace. The next validation step is an independent set of positive and negative examples, including ambiguous service names and calls across Java modules.

The goal is a defensible change plan before implementation. A working example demonstrates a supported case. A production readiness claim requires evidence from representative deployments.

| Milestone | Current implementation | Next acceptance test |
| --- | --- | --- |
| Shared release review | [Scoped portal, review history and operator gate](ENTERPRISE.md#administer-a-shared-review) | Qualify real issuer grants, CI inputs, operator attestations, restore procedures and deployment observations in a bounded pilot |
| Local repository review | [File impact, suggested tests, Git activity and branch comparison](../README.md#review-a-repository-or-a-small-workspace) | [Observe reviewers](USER_WORKFLOWS.md#before-observing-users) finding callers, checking incomplete results and verifying citations |
| Shared service graph | [Signed publication, query replicas and PR reports](ENTERPRISE.md) | Validate freshness, missed dependencies and access boundaries in a [bounded enterprise pilot](ENTERPRISE_REVIEW.md) |
| Revision-aware agent context | [Pinned views, source retrieval and review](CONTEXT.md) with optional SCIP, Springdoc and compatibility checks | Replay independently labeled PR pairs and validate registry policy in staging |
| Agent evaluation | [80 public Spring trials](SHADOW.md) with and without a supplied lookup | Compare native and enriched modes on held-out repositories and measure developer usefulness |
| Python, Java, Go and TypeScript program analysis | [Branch regions, local definitions and control dependencies](INVESTIGATION.md) | Verify against independently labeled programs including exception handlers |
| Automated root-cause analysis | [Rule-based failure classification, propagation paths and code context](INVESTIGATION.md#automated-root-cause-analysis) | Replay independently diagnosed incidents and score explanations separately from service identification |
| Git and configuration correlation | [Current commit, revision comparisons and timeout settings](OPERATIONS.md#investigate-a-deployment) | Evaluate older regressions across successive deployments and actual process overrides |
| Incident replay | [35 synthetic scenarios](EVALUATION.md#incident-replay) with separate service, mechanism and abstention scores | Freeze independent labels for real incidents before scoring |
| Local investigation | [Candidate prioritization and digest checks](OPERATIONS.md#optional-local-prioritization) | Evaluate iterative hypothesis generation against competing explanations with human review |
| Deployment | [Polling, native shard publication, SSH session selection and policy gate](OPERATIONS.md) | Exercise separate hosts, production identity policy, replica freshness, collector delivery and failover |
| Shared access | [Signed-identity load test](TEAM.md) with concurrent refresh | Run a supervised pilot with representative permissions, workloads and recovery drills |
| Cross-provider planning | [Local integration and evidence report](PROVIDERS.md) with optional exports, live stdio queries, scoped traversal, declared policy checks and an offline dashboard. Combined and compiler-enabled native views each recovered six selected links in a five-repository fixture | Evaluate held-out workflows with realistic broker namespaces and compare latency and agent costs across all modes |
| Agent change investigation | Both [cancellation workflow regressions](README.md#replay-the-cancellation-investigation) passed over stdio MCP on eight fictional files. Two consumers, 14 verified citations and one declared type conflict. Removing the staging observation disconnected tracking while preserving carrier cancellation | Evaluate whether an agent independently identifies the reservation restriction and missing carrier policy on a held-out request with independently labeled evidence |
| Compiler-backed call graph and cross-file flow | [Compiler analysis](COMPILER.md) covers typed calls in TypeScript, Java and Go, scoped diagnostics and Python import flow. The [Go tests](REGRESSIONS.md#go-two-result-initializers) cover parallel assignment and branch joins. | Check two-name positional reassignments inside nested exhaustive branches. Straight-line arms and unconditional nested blocks already have coverage. |
| Hierarchical slicing | [Directional slices](SLICES.md) group facts by source region and track supported Python branches, loop paths and overwritten values. | Check the same first-iterable and filter distinction with a nested async dictionary comprehension |
| Business capability discovery | [Scoped MiniLM evaluation](DISCOVERY.md#fictional-request-evaluation) retrieved 10/12 fictional targets in the top five and returned empty lists for 15/20 negatives at 0.25 | Tune the cutoff on separate calibration data and verify on independently labeled requests with mixed node types |
| Federated identity | [Federated gateway](IDENTITY.md) verifies signed access tokens and intersects grants. An offline simulated issuer tests key overlap, retirement, policy failures and recovery | Rehearse the documented rotation procedure with a staging provider and relay |
| Multi-repository evaluation | [Public two-repository regression](EVALUATION.md) with 31 expected method pairs and one historical field change, a synthetic scale benchmark and a [four-repository synthetic radio replay](EVALUATION.md#synthetic-radio-network) with frozen labels (3/3 pairs per snapshot, one runtime publisher unscored) | Evaluate a separate held-out application and historical changes with independent labels |

## Provider evaluation priorities

The [five-repository comparison](PROVIDERS.md#comparison) shows what each adapter adds to one workflow. Use the compiler-enabled native run as the baseline for the next evaluation. Freeze expected paths and explicit partner decisions before inspecting predictions. Report how often a provider adds a new correct path, merely corroborates an existing path, or introduces a wrong one. Measure index maintenance, agent latency and token use separately.

See the [compiler regression catalog](REGRESSIONS.md) for covered patterns and examples. The [accuracy guide](ACCURACY.md) separates measured results from open evaluation work.

## Verification

Run `.venv/bin/python -m unittest discover -v` from the repository root with the optional grammars installed. Run `.venv/bin/python -m benchmarks.benchmark --pairs 5000 --queries 200` for the synthetic baseline. Report the corpus and measurement method with each result. Real incidents and private repositories require independent permission to publish.


## Mixed-language release check

Install the [optional compiler tools](COMPILER.md) and grammar pack. Run `.venv/bin/python -m unittest -v tests.test_mixed` and confirm all tests run without skips. The fixture follows Java through Kafka to TypeScript and Python in two Git checkouts. Editing a TypeScript endpoint and renaming a Python module must refresh three files, remove the old module and avoid invoking Java and Go again. Editing and deleting hidden Java and Go files must refresh two files and remove two. Nine tables, including call_gaps and excerpts, must match a clean rebuild. Restricting the agent to the orders checkout must hide the other consumer, its evidence and its revision. Hidden call counts, samples and truncation must disappear from `index_status`.

The indexer rejects compiler batches that mix languages or top-level access scopes before resolution. A filesystem regression compares fresh Java and Go reports for visible callers while a sibling folder supplies no declaration, a bodyless declaration or an implementation. All three reports must match for each language. Moving the implementation under the caller’s folder must clear both gaps.
