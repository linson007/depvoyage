# Public project benchmark

Start with the [six-project call benchmark](#reproduce-the-latest-call-results) for a reproducible compiler check. The service, deployment and incident experiments isolate different behaviors and report their limitations alongside the results.

## Service resolution

The [latest results](../benchmarks/priority_results.json) cover the same 18 call sites and pinned revisions as the [baseline](../benchmarks/public_results.json). The [first service rerun](../benchmarks/service_results.json) found seven remote handlers. The second recovered the two remaining Sock Shop links and all nine local calls.

| Project | Remote calls | Local calls | Main evidence |
| --- | ---: | ---: | --- |
| Online Boutique | 3/3 | 1/1 | Go product catalog and shipping plus JavaScript payment |
| OpenTelemetry Astronomy Shop | 2/2 | 1/1 | Product and payment handlers |
| Spring PetClinic Microservices | 2/2 | 1/1 | Owners and visits |
| Sock Shop | 2/2 | 1/1 | Payment authorization in Go and shipping in Java |
| Saleor | — | 3/3 | GraphQL mutation to cancellation and gift card actions, then an event |
| Medusa | — | 1/1 | Workflow to the order cancellation step |
| Apache Kafka | — | 1/1 | Producer to sender in the full repository with separate Java source sets |

The labels stayed fixed. Scoring now also accepts inferred workflow calls and two-hop service paths through `find_path`. All nine remote paths were verified separately through MCP stdio after removing temporary checkouts. This suite was used during development. It measures recovery of selected positive cases and cannot establish general accuracy or false-positive rates. The three TypeScript errors in each of Astronomy Shop and Medusa and three Kafka archetype template errors remain visible. Strict mode fails on these file errors even when every selected link is present.

### How a service link is inferred

- **Go callers.** DepVoyage matches generated client constructors, receiver fields and simple aliases against the local module import and a generated full-method constant. Conflicting assignments and conflicting wire names are skipped. Keep the module, generated package and importing code inside the same top-level repository folder. Index the parent directory of the repositories.
- **Go handlers.** A registration such as `pb.RegisterBillingServer(server, handler)` with a locally constructed pointer identifies a receiver. The matching exported method must use `context.Context` and be in the registration directory. The package-qualified RPC name connects services across repositories. Deleting a registration or changing a generated name updates inferred edges on refresh.
- **JavaScript handlers.** The TypeScript grammar reads a narrow CommonJS subset. The parser recognizes explicit gRPC service registrations with literal method keys pointing to named functions or class methods bound to `this`. The evidence cites the registration. Dynamic factories, ESM imports and arbitrary JavaScript call resolution remain outside this extractor.
- **Protobuf.** Package, service and RPC declarations supply contract citations. An interface declaration alone does not establish a running server. Stale generated files can disagree with a newer contract.
- **Spring.** The matcher follows a `WebClient.Builder` field through `build().get().uri(...)` and similar verbs. It uses a literal URL or a string field default plus a literal suffix, a single-label host, a conventional Spring module layout and a nested `spring.application.name` in application YAML. Path parameter names normalize to `{}`. Query parameters are ignored. Profile overrides, runtime field mutations, duplicated service names, external DNS and proxies can change routing. Multiple matching handlers remain candidates.

- **Java wrappers.** With javac enabled, a URI getter must return a `ServiceUri` with a literal `Hostname` and path. The wrapper must pass its first parameter through `RequestEntity` and exchange the request. The graph uses a logical service name. An optional deployment domain, DNS override or custom wrapper behavior can change actual routing. A Spring controller can declare an explicit RequestMapping verb. Both YAML and application.properties can supply the Spring service name.
- **Go kit.** The matcher joins literal mux methods and paths to endpoint factories, calls on the service interface and a unique constructor returning a concrete pointer. A Compose service key and explicit hostname matching the Go package in the same directory supply the service name. Multiple candidate constructors suppress the match. Runtime middleware and alternate wiring still require review.

The links represent possible calls. Confirm the actual destination with runtime evidence. For example, [checkout calls Charge](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/checkout/main.go#L512) and [payment registers a JavaScript handler](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/payment/index.js#L46). The graph joins them through `grpc:oteldemo.PaymentService/Charge`.

Reproduce the four-project rerun with the [expanded contributor setup](../CONTRIBUTING.md#run-locally).

```sh
python -m benchmarks.benchmark_public --fetch --compiled --project boutique --project otel --project spring --project socks
python -m unittest tests.test_service_links -v
```

## Commerce workflows

Python import resolution now visits methods in top-level classes, using the method symbol table to reject locally shadowed imports. This covers Saleor's class method. It does not infer arbitrary receiver types. TypeScript follows constant bindings created by named imports of `createStep` and `createWorkflow` from the Medusa workflows SDK, including import aliases. Calling a step or a workflow's `runAsStep` emits an inferred `ts_workflow` edge. A similarly named local function does not qualify.

## Java source sets

`index` and `sync` accept `--java-modules` to run javac per `src/<source-set>/java` tree within each top-level access scope. Other Java files share their scope's fallback group. This directory heuristic does not evaluate Maven or Gradle. Calls between groups can be missed. Use `--java` for one compilation per scope when cross-module resolution matters. Changing modes rebuilds the index.

For known dependencies across source sets, pass a comma-separated group to either command. Paths are relative to the indexed root. Each group must stay within one top-level directory. Repeat the flag for disjoint groups. It implies `--java-modules`. Membership changes rebuild the index. An edit or deletion reanalyzes the affected group, including its unchanged callers. Keep the same flags on each refresh.

```sh
depvoyage --db /tmp/shop.sqlite index ./repos --git --java-group shop/api/src/main/java,shop/core/src/main/java
```

This grants mutual visibility to the selected sources. Check the actual build dependencies before grouping. The analyzer does not enforce directed build rules or load external jars. The [cross-module test](../tests/test_phase_validation.py) resolves a method in a sibling module, excludes a competing test definition and removes the edge when the callee disappears.

Kafka was split into 118 groups. A JDK 17 compiler assertion interrupted analysis of a switch expression. JDK 27 completed the full repository and recovered the expected call. The repeat run indexed 6,720 file records in 264.69 seconds and refreshed in 14.2 ms. Separate compiler invocations have a cold-start cost. An unchanged refresh processed zero files. The [incremental test](../tests/test_priority.py) edits one file in a two-file source set, then checks Git blob reads and compiler batches against the adjacent module and test source set.

The current module mode compiles the bundled analyzer once per dirty refresh and caches method lookups by compiler identity inside each isolated javac task. On the pinned Kafka snapshot, the helper alone took 260.31 seconds cold. With method caching the run took 155.67 seconds cold and 11.59 ms unchanged. The same 6,720 file records, selected call target and three archetype template errors were recorded. These are single runs with other local jobs active. They do not establish a portable speedup or full graph equivalence.

## Deployment discovery

With PyYAML installed, the indexer reads YAML under `k8s/`, `kubernetes/` and `kubernetes-manifests/`. The example path below uses Online Boutique's pinned checkout.

```text
Deployment/checkoutservice
  → paymentservice.default.svc:50051
  → Service/paymentservice
  → Deployment/paymentservice
```

The three additional probes cover payment, product catalog and shipping. They are separate from the 18 call labels. Addresses must be literal host and port pairs in environment variables ending in `_ADDR` or `_ADDRESS`. The TCP Service port must match, and all selector labels must match the pod template in the same namespace. Deployment, StatefulSet and DaemonSet are supported. Names are scoped to the top-level folder. Use separate snapshots for separate clusters. The extractor skips secret references, templated hostnames and external-name services. Manifest excerpts are withheld because a single YAML line can contain unrelated values.

## Live payment test

The opt-in [payment runner](../benchmarks/benchmark_payment.py) executes the pinned Astronomy Shop payment function with a small gRPC server and a separate checkout client on loopback. It checks source and lockfile digests, installs Node packages with lifecycle scripts disabled, substitutes an in-memory flag provider and silences the application logger. Node is granted network access for local gRPC. Run in a disposable development environment with Node 26 and npm. This is separate from normal indexing and CI.

```sh
python -m benchmarks.benchmark_payment /path/to/opentelemetry-demo
```

The local repository must contain the [pinned revision](https://github.com/open-telemetry/opentelemetry-demo/tree/312df1f4dd3e8e32800bf1be195d85057e0daf20). The runner uses synthetic request baggage, checks trace and parent IDs across processes and passes OTLP through the index and MCP dispatcher. The injected payment failure produced a payment candidate with an inconclusive cause. A generic Error does not justify a specific diagnosis. The healthy control produced no observed failure. This tests one service function with a harness. The [cluster runner](../benchmarks/benchmark_cluster.py) repeats the exercise with checkout and payment in separate pods behind a ClusterIP Service. The local kind run on Kubernetes 1.34.0 produced the same failure and healthy results. It waits for the payment endpoint and gRPC channel, reads serialized OTLP spans from the pod logs and checks trace continuity before diagnosis. The fault is an application flag. Infrastructure failures, the full demo stack and an external collector remain untested.

With local Docker, kind, kubectl, npm and the same pinned repository available, run the following command. It creates and deletes a dedicated cluster with an isolated kubeconfig. Docker may retain downloaded images and build cache.

```sh
python -m benchmarks.benchmark_cluster /path/to/opentelemetry-demo
```

## Reproduce the latest call results

Follow the [contributor setup](../CONTRIBUTING.md#run-locally) and use JDK 27 for the Kafka command. The first command runs six projects. The second selects Kafka and its compiler mode.

```sh
python -m benchmarks.benchmark_public --fetch --compiled --project boutique --project otel --project spring --project socks --project medusa --project saleor
python -m benchmarks.benchmark_public --fetch --java-modules
python -m unittest tests.test_priority tests.test_service_links -v
```

## Original seven-project baseline

The [original benchmark](https://github.com/linson007/depvoyage/tree/b6a7771) measured nine pinned repositories across seven projects. All nine selected remote calls were unresolved at that revision.

See the [pinned inputs and labels](../benchmarks/benchmark_public.py) and [recorded results](../benchmarks/public_results.json) for every source line, intended destination, alternative direct targets and file error. Snapshots were read as Git objects. The applications were never built or started.

## Standard indexing

<details>
<summary>Engineering appendix · Per-project indexing and error counts</summary>

One local run on macOS with Python 3.13.15 and optional language grammars. File counts include files with errors. Unsupported extensions and skipped directories are outside these counts. Timings exclude downloads and vary with machine load.

| Project | File records | File errors | Cold index | Unchanged refresh |
| --- | ---: | ---: | ---: | ---: |
| Online Boutique | 91 | 0 | 324 ms | 7 ms |
| OpenTelemetry Astronomy Shop | 192 | 3 | 803 ms | 15 ms |
| Sock Shop orders, payment and shipping | 80 | 0 | 125 ms | 20 ms |
| Spring PetClinic Microservices | 74 | 0 | 69 ms | 9 ms |
| Saleor | 4,433 | 0 | 45.13 s | 8 ms |
| Medusa | 9,317 | 3 | 15.54 s | 17 ms |
| Apache Kafka | 6,706 | 3 | 19.66 s | 16 ms |
| **Total** | **20,893** | **9** | | |

Every unchanged refresh reindexed and removed zero files. The parser reported syntax errors in three Astronomy Shop styled TypeScript files, three Medusa TypeScript files and three Kafka Java archetype templates. The standard index recovered one of the 18 selected calls, Saleor's order cancellation event.

</details>

## Call recovery with optional analysis

Each row uses the indicated analysis. A dash means no probe in that category. The Kafka module run has a smaller scope and is reported separately.

| Project | Analysis | Cross-service | Local | What happened |
| --- | --- | ---: | ---: | --- |
| Online Boutique | Go | 0/3 | 1/1 | Checkout reached its charge helper. Product lookup, payment and shipping stopped short of gRPC handlers. |
| Astronomy Shop | Go | 0/2 | 1/1 | Checkout reached its charge helper. Product and payment implementations were missing. |
| Sock Shop | Java | 0/2 | 1/1 | Orders resolved its payment URI getter. Neither payment authorization nor shipping reached the other repository. |
| Spring PetClinic Microservices | Java | 0/2 | 1/1 | The visits client resolved its ID formatter. Gateway requests did not reach the owner or visits handler. |
| Saleor | Python | — | 1/3 | The cancellation action reached its event function. Both calls from the GraphQL mutation class method were missing. |
| Medusa | TypeScript | — | 0/1 | The workflow's call to a step created by a factory was unresolved. |
| Apache Kafka | Java, full repository | — | Incomplete | The Java helper exceeded its 120-second timeout. |
| Kafka client module | Java, 1,359 main sources | — | 1/1 | KafkaProducer reached Sender.wakeup. Compilation and storage took about 10 seconds with no file errors. |

The [earlier Angular and Spring evaluation](EVALUATION.md) covered explicit OpenAPI operations. Spring PetClinic Microservices uses another gateway and different call patterns. Keep those results separate.

### How to interpret misses

A hit requires a direct compiler or Python import binding from the labeled source line to the expected file and function name, or a TypeScript HTTP call resolved through an OpenAPI operation to that implementation. Target line numbers verify the source labels. Overloads with the same name in one file are not distinguished. A generated client, matching string or URI getter cannot establish the remote implementation. The benchmark does not measure free-text discovery, arbitrary graph paths or false-positive rates. These hand-selected cases cannot estimate accuracy across the projects.

## Synthetic incident replay

The [offline trace tests](../tests/test_public_benchmark.py) simulate checkout calling payment. They model the [generic payment exception](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/payment/charge.js#L59-L67) and two controls. A generic Error yielded an inconclusive diagnosis, DeadlineExceeded identified a payment timeout and a healthy trace yielded no observed failure. These tests exercise OTLP conversion, indexing and diagnosis. Live trace collection and fault injection remain unverified.

## Reproduce

Use the [latest call results commands](#reproduce-the-latest-call-results) for the six-project compiler run and Kafka module run. The component commands below exercise one compiled project, standard indexing across the suite, the Kafka client module and the offline replay tests. Each benchmark output line is a JSON report.

```sh
python -m benchmarks.benchmark_public --fetch --project socks --compiled
python -m benchmarks.benchmark_public --fetch
python -m benchmarks.benchmark_public --fetch --kafka-clients
python -m unittest tests.test_public_benchmark -v
```

To retry the whole Kafka Java analysis, run `python -m benchmarks.benchmark_public --fetch --compiled --project kafka`. A compiler timeout exits nonzero. Add `--strict` to also fail on file errors or missed probes. For offline runs, replace `--fetch` with `--root /path/to/snapshots` and arrange repositories as `<root>/<project key>/<repository name>` at the exact pinned commits. For example, the socks directory contains orders, payment and shipping.

## Next engineering priorities

1. Expand gRPC coverage to additional client languages and check generated code against contract revisions.
2. Test service-name collisions, middleware and dynamic host selection on independently labeled workloads.
3. Measure false links on unseen commerce workflows and dynamically dispatched methods.
4. Measure lost Java calls across source sets and reduce repeated compiler startup cost.

## Independent Python checks

The [site labels](../benchmarks/holdout.json) were committed in [d814eb2](https://github.com/linson007/depvoyage/commit/d814eb2) before the first scoring run. Each row records file, line, expected implementation and one specific incorrect implementation. The three repositories were outside the original development set. These hand-selected examples now serve as regressions. Future accuracy claims need fresh samples.

| Pinned project | Imported functions recovered | Object or proxy calls recovered | Incorrect targets selected |
| --- | ---: | ---: | ---: |
| [Flask](https://github.com/pallets/flask/tree/49943b5a94413a530761350f04e896f76e8d620e) | 4/4 | 0/1 | 0/5 |
| [HTTPX](https://github.com/encode/httpx/tree/e347fb5e93b91f7cf63a575f595f33db8d90fe20) | 4/4 | 0/1 | 0/5 |
| [Requests](https://github.com/psf/requests/tree/76dfda3dbbe33933fa68700320ad889a3b97aa6a) | 4/4 | 0/1 | 0/5 |

The scorer checks direct indexed call edges and resolved Python import bindings at the labeled line. Each missed call needs receiver information. For example, HTTPX has both synchronous and asynchronous clients with a method named `request`. Abstaining avoids choosing the wrong one. The 15 negative checks include three same-name alternatives and twelve other helpers. They count only the specified distractors and cannot estimate overall precision. A [separate regression](../tests/test_phase_validation.py) exercises duplicate names in two repositories and a shadowed local parameter.

### Historical change prediction

The [replay](../benchmarks/benchmark_holdout.py) starts from one manually chosen production file per PR and indexes the first parent in a fresh repository. It predicts direct caller and callee files within the package before fetching the merged commit. It then verifies the parent and compares against other changed Python files under the same package. The PR title informed the seed choice. Tests outside the package and documentation are excluded.

| Merged PR | Seed | Predicted | Other files changed | Matches |
| --- | --- | ---: | ---: | ---: |
| [Flask #5637](https://github.com/pallets/flask/pull/5637) | app.py | 2 | 0 | 0 |
| [Flask #5812](https://github.com/pallets/flask/pull/5812) | ctx.py | 0 | 10 | 0 |
| [Requests #7328](https://github.com/psf/requests/pull/7328) | sessions.py | 5 | 0 | 0 |
| [HTTPX #3116](https://github.com/encode/httpx/pull/3116) | _client.py | 2 | 0 | 0 |

All four seeds changed. The nine proposed neighbors stayed unchanged. All ten missed files came from one refactor. Co-change measures what developers edited and can omit real dependencies. A reviewer can use the graph to inspect relationships, but this one-hop rule is unsuitable for automatically deciding which files require edits. A useful next experiment would compare symbol-level changes and type references against this baseline on new PRs.

Run with a fresh directory and network access. The command downloads Git objects and reads source without executing the projects. Omit both flags for offline call scoring on the pinned snapshots. See the [recorded results](../benchmarks/validation_results.json) for individual misses and predictions.

```sh
python -m benchmarks.benchmark_holdout .depvoyage/holdout --fetch --history
```

## Repository fan-out

These single-machine measurements keep 5,000 publisher and consumer pairs fixed across 10,000 files. Each run issues 200 in-process queries. Every unchanged refresh read zero source blobs. Editing one file caused one blob read and one file reindex. Refresh time still grows with repository count because checking Git heads takes time.

| Git repositories | Cold index | Unchanged refresh | One edit | Query p95 |
| ---: | ---: | ---: | ---: | ---: |
| 100 | 4.13 s | 143 ms | 173 ms | 0.075 ms |
| 500 | 9.68 s | 712 ms | 747 ms | 0.069 ms |
| 1,000 | 16.75 s | 1,439 ms | 1,485 ms | 0.068 ms |

All synthetic endpoints had unique identifiers and all sampled queries returned the expected endpoint. This exercise leaves concurrent developer load, network latency and production repository sizes unmeasured.

```sh
for n in 100 500 1000; do
  python -m benchmarks.benchmark --pairs 5000 --queries 200 --repos "$n"
done
```

### Gateway access under load

A separate local gateway exercise used 550 synthetic identities across 55 teams. A fixed-grant run with 16 clients verified 550 requests with p95 latency of 105.43 ms. A 30-second run used 32 clients, 16 workers and seven rounds of team reassignment. Each round revoked access for 55 subjects while an index writer refreshed the data. The harness checked team-scoped evidence, expected denials and audit counts for 3,850 requests, including 385 denials. Round p95 latencies ranged from 134.88 to 177.73 ms.

The fixture mixes graph expansion, flow inspection, change investigation and incident diagnosis. The gateway workload uses small team fixtures on a local socket. The 1,000-repository test runs separately. This leaves sustained simultaneous use by 500 developers on real data unverified.

```sh
python -m benchmarks.benchmark_team --users 550 --clients 16 --teams 55 --mixed
python -m benchmarks.benchmark_team --users 550 --clients 32 --teams 55 --mixed --rotate-grants --duration 30 --interval 5
```

### Reviewing a proposed Python edit

The [updated results](../benchmarks/symbol_results.json) retain the original labels and use them as a development regression. HTTPX and Requests now resolve context-managed clients. Flask's dynamic application proxy remains unresolved. Total recovery rose to 14/15, with zero selections of the 15 named distractors.

The pre-edit baseline above uses only the original snapshot. With the added receiver edges, the same pre-edit rule suggests 15 unchanged files and still misses all ten edits. A second experiment supplies the proposed version of **one seed file**. It compares that file's old and new ASTs, ignores location changes and queries [python_impact](COMPILER.md#python-symbol-impact) for changed or removed functions, classes and methods on the parent index. Editing a method also changes its containing class. The review can therefore surface unrelated importers. Only after the queries finish does the harness read the list of other changed files.

| PR | Suggested files | Matching edits | Missed edits |
| --- | ---: | ---: | ---: |
| Flask #5637 | 7 | 0 | 0 |
| Flask #5812 | 4 | 3 | 7 |
| Requests #7328 | 0 | 0 | 0 |
| HTTPX #3116 | 2 | 0 | 0 |

This review needs a proposed edit and cannot predict the same information before coding. All three matches came from one refactor. Ten suggestions were unchanged. The [holdout command](#historical-change-prediction) runs both experiments with `--history`.

## Compiler holdout

The [labels](../benchmarks/compiler_holdout.json) were fixed in [8898647](https://github.com/linson007/depvoyage/commit/8898647) before scoring. Each case checks the source path, line, compiler relation and exact target against one nominated alternative. [Recorded results](../benchmarks/symbol_results.json) show six hits each in [Gson](https://github.com/google/gson/tree/e44a74aa314719656369f5f6773fe0d358f8a8cd), [Gorilla Mux](https://github.com/gorilla/mux/tree/db9d1d0073d27a0a2d9a8c1bc52aa0af4374d265) and [Ky](https://github.com/sindresorhus/ky/tree/1feef4d0774c3704a5bf1e36f3c9f4e10367b72a). The 412 indexed files produced zero file errors and none of the 18 distractors appeared. These hand-picked library calls cover a narrow set of compiler edges. They do not measure arbitrary dispatch, production precision or cross-service accuracy.

Install the [compiler prerequisites](../CONTRIBUTING.md#run-locally) and use a fresh folder. The runner reads pinned Git objects without building or executing the projects. Omit `--fetch` for a repeat using those repositories.

```sh
python -m benchmarks.benchmark_compiler_holdout .depvoyage/compilers --fetch
```

### Independent PR review

The [eight PR seeds](../benchmarks/history_holdout.json) cover Starlette and FastAPI. The file names were chosen using PR titles before inspecting changed files. For each PR, the harness indexes the first parent. The pre-edit rule uses direct neighbors of the named file. The review experiment also receives that file's proposed version and queries the original index for symbols it changes or removes. Both score other changed Python files within the production package. A correct suggestion means the file was edited. It does not establish that the edit was necessary.

| Rule on eight PRs | Suggested | Matched | Unchanged suggestions | Missed |
| --- | ---: | ---: | ---: | ---: |
| Before editing, direct neighbors | 23 | 2 | 21 | 2 |
| Original review including imports | 31 | 0 | 31 | 4 |
| Revised review using resolved references and dependencies | 19 | 4 | 15 | 0 |

The [original review](../benchmarks/pr_baseline.json) returned many import-only files and missed module-qualified uses. The [revised review](../benchmarks/pr_refined.json) includes calls, constructor uses, simple type checks and dependencies of changed functions. It leaves import-only references available for inspection. The revised rule was developed on these cases. All four matches came from [FastAPI #15745](https://github.com/fastapi/fastapi/pull/15745) and [FastAPI #16076](https://github.com/fastapi/fastapi/pull/16076). Treat the rerun as a regression check.

Run with GitHub access and Python 3.13. The second command uses six different PRs pinned with the refined implementation.

```sh
python -m benchmarks.benchmark_pr_review
python -m benchmarks.benchmark_pr_review --validation
```

The [six fresh PRs](../benchmarks/history_validation.json) were pinned in [61733a9](https://github.com/linson007/depvoyage/commit/61733a9) before scoring. Each seed changed. Four PRs changed only their seed within the production package. The [validation results](../benchmarks/pr_validation.json) show two other edits in total. The pre-edit rule found neither and suggested 13 unchanged files. The refined review matched `starlette/applications.py` in [Starlette #1897](https://github.com/Kludex/starlette/pull/1897), missed `fastapi/applications.py` in [FastAPI #14986](https://github.com/fastapi/fastapi/pull/14986) and suggested 15 unchanged files. Only one of its 16 suggestions was edited. This sample is small and comes from the same two projects. Use the evidence to guide manual review and avoid automatically scheduling edits from either rule.
