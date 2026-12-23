# Public project benchmark

## Service resolution

DepVoyage recovered **seven of nine selected cross-service calls** in a rerun of the four microservice examples. The [rerun](../benchmarks/service_results.json) and [original baseline](../benchmarks/public_results.json) use the same repository commits, caller lines, target files and function labels. The rerun also checks the two-hop service paths through the MCP tool's `find_path` traversal. The original scorer covered direct calls and OpenAPI implementations only.

| Project | Baseline | Rerun | Remote implementations reached |
| --- | ---: | ---: | --- |
| Online Boutique | 0/3 | 3/3 | Product catalog, payment and shipping |
| OpenTelemetry Astronomy Shop | 0/2 | 2/2 | Product catalog and payment |
| Spring PetClinic Microservices | 0/2 | 2/2 | Owners and visits |
| Sock Shop | 0/2 | 0/2 | Both calls use custom URI and HTTP wrappers |

All four local helper checks passed. Astronomy Shop still has three unrelated TypeScript parse errors. This is a regression suite used during development. Its positive labels cannot estimate false-positive rates or general accuracy. The new index also reads JavaScript, Protobuf and Spring application YAML files, so the baseline file counts below are historical.

### How a service link is inferred

- **Go callers.** DepVoyage matches generated client constructors, receiver fields and simple aliases against the local module import and a generated full-method constant. Conflicting assignments and conflicting wire names are skipped. Keep the module, generated package and importing code inside the same top-level repository folder. Index the parent directory of the repositories.
- **Go handlers.** A registration such as `pb.RegisterBillingServer(server, handler)` with a locally constructed pointer identifies a receiver. The matching exported method must use `context.Context` and be in the registration directory. The package-qualified RPC name connects services across repositories. Deleting a registration or changing a generated name updates inferred edges on refresh.
- **JavaScript handlers.** The TypeScript grammar reads a narrow CommonJS subset. The parser recognizes explicit gRPC service registrations with literal method keys pointing to named functions or class methods bound to `this`. The evidence cites the registration. Dynamic factories, ESM imports and arbitrary JavaScript call resolution remain outside this extractor.
- **Protobuf.** Package, service and RPC declarations supply contract citations. An interface declaration alone does not establish a running server. Stale generated files can disagree with a newer contract.
- **Spring.** The matcher follows a `WebClient.Builder` field through `build().get().uri(...)` and similar verbs. It uses a literal URL or a string field default plus a literal suffix, a single-label host, a conventional Spring module layout and a nested `spring.application.name` in application YAML. Path parameter names normalize to `{}`. Query parameters are ignored. Profile overrides, runtime field mutations, duplicated service names, external DNS and proxies can change routing. Multiple matching handlers remain candidates.

The links represent possible calls. Confirm the actual destination with runtime evidence. For example, [checkout calls Charge](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/checkout/main.go#L512) and [payment registers a JavaScript handler](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/payment/index.js#L46). The graph joins them through `grpc:oteldemo.PaymentService/Charge`.

Reproduce the four-project rerun with the [expanded contributor setup](../CONTRIBUTING.md#run-locally).

```sh
python -m benchmarks.benchmark_public --fetch --compiled --project boutique --project otel --project spring --project socks
python -m unittest tests.test_service_links -v
```

## Original seven-project baseline

The [original benchmark](https://github.com/linson007/depvoyage/tree/b6a7771) measured nine pinned repositories across seven projects. All nine selected remote calls were unresolved at that revision.

See the [pinned inputs and labels](../benchmarks/benchmark_public.py) and [recorded results](../benchmarks/public_results.json) for every source line, intended destination, alternative direct targets and file error. Snapshots were read as Git objects. The applications were never built or started.

## Standard indexing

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

Use the [expanded contributor setup](../CONTRIBUTING.md#run-locally) with Git, Go, a JDK and Node. Allow several GB of temporary disk space. Start with a single project or run the suite. Each output line is a JSON report.

```sh
python -m benchmarks.benchmark_public --fetch --project socks --compiled
python -m benchmarks.benchmark_public --fetch
python -m benchmarks.benchmark_public --fetch --compiled --project boutique --project otel --project spring --project socks --project medusa
python -m benchmarks.benchmark_public --fetch --kafka-clients
python -m unittest tests.test_public_benchmark -v
```

To retry the whole Kafka Java analysis, run `python -m benchmarks.benchmark_public --fetch --compiled --project kafka`. A compiler timeout exits nonzero. Add `--strict` to also fail on file errors or missed probes. For offline runs, replace `--fetch` with `--root /path/to/snapshots` and arrange repositories as `<root>/<project key>/<repository name>` at the exact pinned commits. For example, the socks directory contains orders, payment and shipping.

## Next engineering priorities

1. Expand gRPC coverage to additional client languages and check generated code against contract revisions.
2. Trace custom URI builders and HTTP wrappers in Sock Shop. Keep unknown destinations explicit.
3. Cover Python class methods and TypeScript workflow factories, then retest cancellation with negative controls.
4. Partition large Java analysis by module and verify what cross-module edges are lost. Keep full-repository timeouts visible.
