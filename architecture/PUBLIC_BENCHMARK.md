# Public project benchmark

**Can a developer follow a specific checkout or cancellation call into the code that handles it?** On nine pinned repositories across seven projects, the compiler runs found four local helper calls in the microservice examples. **None of the nine selected remote calls reached the expected implementation** under the scoring rules below. A missing edge should prompt a manual check before approving a change.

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

For example, [checkout calls Charge](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/checkout/main.go#L512) and the [JavaScript payment service registers its handler](https://github.com/open-telemetry/opentelemetry-demo/blob/312df1f4dd3e8e32800bf1be195d85057e0daf20/src/payment/index.js#L46). The current language index omits JavaScript. Resolving that boundary requires evidence for RPC dispatch as well as the target language.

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

1. Resolve gRPC service and method pairs across generated clients and handler registrations. Test identical method names on unrelated services.
2. Connect configured service names and HTTP methods to routes across repositories. Reject ambiguous hosts and mismatched verbs.
3. Cover Python class methods and TypeScript workflow factories, then retest cancellation with negative controls.
4. Partition large Java analysis by module and verify what cross-module edges are lost. Keep full-repository timeouts visible.
