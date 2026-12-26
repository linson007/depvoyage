# Release and production readiness

DepVoyage 1.0.0 establishes a stable local change review workflow. The shared gateway, publishing infrastructure and Enterprise portal remain controlled pilots. Production deployment needs evidence from your environment.

## Compatibility in 1.x

The supported local path is `init`, `doctor`, `refresh`, `review` for Git edits and `team-review` for indexed files on Linux and macOS. Keep existing command names, documented arguments and advisory exit semantics compatible within 1.x. A successful review means the report ran. It never establishes that deployment is safe.

The [MCP input baseline](../tests/mcp-v1.json) records the tool names, required arguments, types, bounds and compact membership at 1.0.0. [Compatibility tests](../tests/test_v1_contract.py) check the registry and an end-to-end review on retained evidence. Treat new optional arguments, tools and result fields as additive. Clients should check actual tool discovery, tolerate new fields and verify citations with `file_at` using the returned digest. The [focused review profile](CONTEXT.md#focused-review-profile) uses `get_evidence` instead. Scoped clients can see fewer tools. Report formatting, rankings and exact matches can change with extractor improvements. Internal Python APIs, SQLite tables, generated HTML and URL fragments are outside this contract.

## Upgrade and rollback

1. Record `depvoyage --version`, `depvoyage workspaces list`, optional dependencies, enabled compilers, dashboard home and project MCP settings. Choose a known file and save its current review privately.
2. Stop watch jobs, dashboards, stdio servers and writers. Copy the complete private state directory, including SQLite sidecars, and project configuration into protected backup storage. Use a separate test home for a rehearsal. Avoid copying live databases.
3. Upgrade with the original installer. For a pinned uv tool, set `VERSION` to the approved release and use `uv tool install --force "depvoyage==${VERSION:?}"` for core or `uv tool install --force "depvoyage[languages]==${VERSION:?}"` for the language extra. Preserve any other installed extras. Run `depvoyage doctor --workspace shop` and `depvoyage refresh --workspace shop`, replacing `shop` with a saved name. Run `depvoyage team-review --workspace shop orders/api.py --json` with your known path. Verify owners, callers, coverage and digest changes against the actual checkout. Restart the clients and repeat the check through MCP.
4. A 0.10.18 workspace can refresh in place. For the 1.1 comparison workflow, refresh before editing to establish a managed baseline. Rebuild both [pinned Git indexes](CONTEXT.md#choose-the-right-revision) with matching options to count omitted paths. Previous callers need an indexed baseline before edits. Older or incompatible indexes may require a rebuild. Reapply optional imports at the correct revisions and check saved folder boundaries. The chart version and index format are independent of package versions.
5. To roll back, stop the new processes, set aside the new state, reinstall the exact previous version with its original extras and restore its matching backup and client settings. Repeat the known-file check before resuming work. Keep evidence produced by different graph generations separate.

For a shared deployment, rehearse the [operational procedures](OPERATIONS.md) separately. Check access and publication identity, republish and synchronize, then compare expected revisions under representative grants. A successful local restore does not validate shared recovery.

## What the repository checks

| Check | Evidence | Remaining limit |
| --- | --- | --- |
| Installability | [Package job](../.github/workflows/test.yml) builds a source archive and wheel. [Isolated smoke test](../scripts/check_dist.py) installs the wheel, checks assets and commands, indexes twice and queries MCP after removing the example sources. | Optional compilers and model files need separate provisioning. |
| Correctness | [Tests](../tests) cover extraction, queries, gateway restrictions, identity, synchronization and incident analysis. | Candidate dependencies and incident rankings require human review. Measure false positives and missed links on representative changes. |
| Capacity | [Team workload](TEAM.md) exercises synthetic identities, concurrent queries and grant changes. | The [CI run](../.github/workflows/test.yml#L42) with 550 identities uses 16 clients. It cannot establish capacity for 550 simultaneous requests. |

## Measure the review workflow

Run these from the checkout in separate processes. The guided Commerce replay compares full and compact stdio listings and verifies two subscriber citations by digest. It reports wire bytes and elapsed time, excluding model reasoning. The inventory runs add mixed-language paths, ownership and synthetic history directly to SQLite, then measure private dashboard reads and verify snapshot consistency across a concurrent commit. They exclude parsing, network and browser layout. The private dashboard retains one filtered file ordering per reader so subsequent pages with the same filters reuse that work. A committed change or database replacement clears it. Live Git status and maintenance reports bypass it. Compare first and warm filter timings separately.

```sh
python3 -m benchmarks.benchmark_review
python3 -m benchmarks.benchmark_review --files 10000
python3 -m benchmarks.benchmark_review --files 100000
python3 -m benchmarks.benchmark_pages --services 5000 --rounds 5
```

Run `python3 -m benchmarks.benchmark_release` for all six measurements. CI enforces a 6,000-byte compact response and 250 MiB memory budget. It reports the tighter latency targets alongside broader runner limits. Above 5,000 files the default Files view can page 25 rows at a time directly from SQLite, including path searches and folder filters with code-first or path ordering. This applies before the full inventory is cached. Global facets, additional sort orders and maintenance analyses still require a full inventory. These timings describe the reader operations, excluding browser rendering and the Overview page.

The last command generates one topic with an independent subscriber file per service in memory. It compares every page, including membership details and digests, between separate impact queries and the local PR iterator. It alternates execution order and reports median total read time. Database setup, HTTP, discovery of changed contracts and report formatting are outside the timing.

For a starting list, run `python3 -m benchmarks.benchmark_cases mine /path/to/repository --after 2026-01-01 --count 25` on an approved local history. Confirm the proposed pairs independently. Before measuring adoption, freeze at least 30 historical changes across teams. Include genuine no-impact cases, duplicate route names, missing parsers and dynamic calls. Have owners label callers, owners, tests and expected unknowns without seeing predictions. Hold back those labels from reviewers. Rotate editor search, ordinary agent search, compact MCP, full MCP and dashboard review across comparable tasks. Track setup time, time to first verified external caller, omitted and incorrect callers, unsupported assurances and reviewer corrections. Record model, tool, grant and snapshot versions. Keep the study private and advisory. Synthetic latency cannot establish reviewer productivity.

### Verify pinned Git changes

Use the [Fineract regression runner](../benchmarks/benchmark_fineract.py) from a source checkout with Python 3.13, Git, SQLite FTS5, the [language dependencies](../requirements/languages.txt) and several GiB of temporary disk space. The fetch commands download public objects. The verification runs offline against the pinned commits, without starting Fineract or executing Gradle.

```sh
repo=$(mktemp -d)
git init -q "$repo"
git -C "$repo" remote add origin https://github.com/apache/fineract.git
git -C "$repo" fetch --no-tags --depth=2 origin $(python3 -m benchmarks.benchmark_fineract "$repo" --commits)
git -C "$repo" fetch --no-tags --depth=32 origin $(python3 -m benchmarks.benchmark_fineract "$repo" --recent --commits)
python3 -m benchmarks.benchmark_fineract "$repo"
python3 -m benchmarks.benchmark_fineract "$repo" --recent
```

The default six cases check first parents, exact changed paths, PR gate outcomes, Avro additions and cited Cucumber definitions. Use `--reverse` to change replay order. The separate `--recent` set covers 30 consecutive first-parent changes ending at a fixed revision. It checks reviewed file digests against Git, accounts for omissions, compares the final incremental graph and search sources with a clean build and checks an unchanged refresh. A failed invariant stops the run. Delete the disposable repository after verification.

These are development regressions. The matches measure consistency with Git and the recorded expectations. Use different, independently labeled cases for the paired study below.

### Score independently labeled reviews

Use one approved private index per snapshot and one JSON object per line in a separate labels file. This example matches the Commerce fixture.

```json
{"paths":["orders/api.py"],"services":["shipping","warehouse"],"owners":["team:shop/shipping","team:shop/warehouse"],"tests":["orders/tests/test_cancel.py"],"gaps":[]}
```

Run `python3 -m benchmarks.benchmark_review_labels graph.sqlite labels.jsonl` from a checkout. The local scorer opens one read-only transaction and outputs counts. Include all five arrays, using empty arrays for expected absences. Use unique path sets within a snapshot. Label services by name and owners by their exact downstream team IDs. Resolve ambiguous service names before scoring. The [scorer](../benchmarks/benchmark_review_labels.py) compares returned service names, owner sets, test paths and gap codes independently. Inspect incorrect service-to-owner assignments separately.

Divide matched counts by reported counts for precision and by expected counts for recall. Leave zero denominators undefined. Check controls with unexpected predictions and incomplete or truncated reviews individually. The scorer measures the bounded review output. It cannot establish reviewer productivity, prove caller completeness or replace the independent label study above. Keep labels, snapshots and detailed failures private.

## Before expanding a pilot

1. Assign service and data owners. Review [security boundaries](../SECURITY.md) and classify each source. Restrict index, backup, audit and report access. Verify a revoked user loses access across every replica and an unauthorized user receives no evidence.
2. Follow [operations](OPERATIONS.md) in staging with the intended identity provider, transport and replica topology. Simulate a failed publication and a missing replica. Restore a backup and verify query results and grants. Record recovery time and data loss against agreed targets.
3. Replay a representative mix of MCP queries while indexing and rotating grants. Measure tail latency, error rate, memory, disk usage and snapshot age under expected peak concurrency. Agree on limits and alerts with the service owner before rollout.
4. Pin the reviewed artifact and tool versions. Rebuild incompatible indexes from source. Rehearse rollback with the previous binary and its matching snapshot. Record the version, test results, unresolved risks and rollout owner.

Keep the pilot limited until these checks pass. See [evaluation](EVALUATION.md) for measured workloads and [the roadmap](ROADMAP.md) for planned work.

## Run a paired historical study

Use `python3 -m benchmarks.benchmark_study labels.jsonl trials.jsonl` on private inputs. Freeze at least five historical changes in each of `api`, `event`, `library`, `removal`, `ambiguous` and `control`. Use an opaque case identifier tied to one repository, base, head and pinned snapshot in a private register. Have independent maintainers identify affected components and decide whether a safety assurance would be false before seeing trial results. Keep the labels hidden from participants. Record grant, model, tool and environment versions. Randomize order and avoid showing a reviewer the same change twice.

A label row and one trial row follow. Use separate files. Replace these examples with real observations.

```json
{"case":"change-01","scenario":"event","independent":true,"affected":["shipping"],"unsafe":true}
```

```json
{"case":"change-01","workflow":"compact","found":["shipping"],"seconds":70,"first_verified_seconds":18,"tools":5,"tokens":950,"assured_safe":false}
```

Collect exactly one adjudicated result per case for each workflow. Use `editor` for ordinary search, `agent` without DepVoyage, `compact` and `full` with MCP, and `dashboard` for a developer review. Use null for absent first verification and zero for unused tools or tokens. Keep incorrect suggestions in the found list. The scorer checks input completeness and prints aggregate metrics, including changes where compact or full MCP identified a labeled component missed by the unaided agent, or the dashboard identified one missed with editor search. Inspect misses and false assurances separately. The scorer cannot establish label independence. The bundled test exercises only synthetic inputs.
