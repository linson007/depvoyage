# Measuring a real cross-repository dependency

**Question.** Given a TypeScript service method, which Java controller handles the HTTP operation? The evaluation uses two independently versioned public projects, [Spring PetClinic Angular](https://github.com/spring-petclinic/spring-petclinic-angular/tree/eefa436ea781674773cbf3496fe345dd075f382d) and [Spring PetClinic REST](https://github.com/spring-petclinic/spring-petclinic-rest/tree/476026ae8bc519b197bc70d55f936b3c6449972d).

The [recorded evaluation snapshot](https://github.com/linson007/depvoyage/blob/6a77229/architecture/EVALUATION.md) was checked in on 24 December 2026 and pins the two source revisions above. The PetClinic, historical replay, Git timing, model classification and PRAXIS label figures below describe historical manual runs. The linked runners show how to reproduce them.

## Which benchmark answers your question?

| Question | Fixture and measure |
| --- | --- |
| How well do calls resolve across unfamiliar stacks? | [Seven public projects](PUBLIC_BENCHMARK.md), direct implementation checks, parse errors and compiler limits |
| Does adding Graphify or Repowise reveal more relationships? | [Five fictional repositories](PROVIDERS.md#comparison), six direct links, two false-link checks and reachable endpoints |
| Does the native compiler close the same gap? | [TypeScript baseline](PROVIDERS.md#check-the-compiler-baseline) on those same repositories |
| Can an agent identify the warehouse restriction? | [Scripted MCP walkthrough](README.md#replay-the-cancellation-investigation) and [curated policy demo](PROVIDERS.md#start-with-the-native-engine) |
| How much source does a refresh read? | [Synthetic Git benchmark](#how-much-source-is-reread) with 50 checkouts |
| Does business-language retrieval find the right label? | [MiniLM evaluation](DISCOVERY.md#fictional-request-evaluation) with positive and negative requests |

The PetClinic results below measure native HTTP resolution between two public projects. The adapter comparison measures selected relationships on a different fixture. Keep their denominators separate.

## Reproduce the run

Install [language and compiler dependencies](../README.md#resolve-typescript-calls-across-files), including PyYAML. Run the following from the repository root.

```sh
.venv/bin/python -m benchmarks.benchmark_petclinic --fetch
```

The command fetches two exact Git revisions into a temporary directory, indexes committed objects using an in-memory SQLite database, checks an unchanged refresh and evaluates 31 forward queries. It never builds or starts the applications. Network transfer and installation time are outside the index timing. To reuse existing checkouts at the pinned revisions, provide `--root /path/to/parent` instead. The expected directory names are the original repository names.

## Walk through one case

```mermaid
flowchart LR
    A["OwnerService.getOwnerById"] -->|compiler resolves base URL and method| B["GET /petclinic/api/owners/{}"]
    B -->|OpenAPI| C["getOwner"]
    C -->|inferred implementation| D["OwnerRestControllerV1.getOwner"]
```

- The [client method](https://github.com/spring-petclinic/spring-petclinic-angular/blob/eefa436ea781674773cbf3496fe345dd075f382d/src/app/owners/owner.service.ts#L52-L56) concatenates an entity path and an identifier. The base URL comes from the [client environment](https://github.com/spring-petclinic/spring-petclinic-angular/blob/eefa436ea781674773cbf3496fe345dd075f382d/src/environments/environment.ts#L24-L27).
- The [server contract](https://github.com/spring-petclinic/spring-petclinic-rest/blob/476026ae8bc519b197bc70d55f936b3c6449972d/src/main/resources/openapi.yml#L206-L210) supplies an operation ID. Matching includes method, scheme, host, port and path. Path parameters normalize to `{}`.
- The [controller](https://github.com/spring-petclinic/spring-petclinic-rest/blob/476026ae8bc519b197bc70d55f936b3c6449972d/src/main/java/org/springframework/samples/petclinic/rest/controller/v1/OwnerRestControllerV1.java#L87-L95) overrides a method with that operation name. DepVoyage treats the match as inferred within the same top-level folder. It does not compile the generated Java interface.

## Recorded local run

| Measurement | Value |
| --- | ---: |
| Indexed files | 214 |
| Cold indexing | 441 ms |
| Unchanged refresh | 15 ms |
| Median in-process query | 0.025 ms |
| Expected direct method pairs | 31 |
| Recovered pairs | 31 |
| Extra pairs for those callers | 0 |

The [expectations](../benchmarks/benchmark_petclinic.py) cover owners, pets, pet types, specialties, vets and visits. For example, adding a pet belongs to the owner controller. The metric compares exact caller and handler identifiers. It counts every returned implementation within three forward hops for those callers. The [contract tests](../tests/test_contracts.py) separately exercise a wrong HTTP verb, changed host, same operation name in another repository and restricted access.

**Interpretation.** This is a regression corpus used while developing the extractor. It measures direct link recovery for selected starting functions on one application. It cannot estimate general accuracy, historical change recall, token savings or latency across thousands of repositories. A held-out evaluation should freeze expected pairs before inspecting predictions, include missing and ambiguous calls, and count unsupported cases. Report its results separately.

## Coverage boundaries

The TypeScript compiler follows a limited set of initializers, template substitutions and string concatenations in calls to this.http, http and axios. An unknown path parameter represents one segment. The OpenAPI loader reads openapi.yml, openapi.yaml and openapi.json with explicit version 3 operations, operation IDs and absolute server URLs. It does not follow remote references. Matching environments by their literal addresses can join unrelated local development servers. Verify deployment identity before acting on any match.

## Historical replay — making a visit date required

A [server change](https://github.com/spring-petclinic/spring-petclinic-rest/commit/5180cc9bd0163393c4e628bedc1bc4c27cfaab1b) added date to the required fields of VisitFields. The [replay](../benchmarks/benchmark_history.py) indexes the [parent server commit](https://github.com/spring-petclinic/spring-petclinic-rest/tree/d35009035de3b6981d8aaaaf7ac4c0995e89ff91) and a [contemporaneous client revision](https://github.com/spring-petclinic/spring-petclinic-angular/blob/328115dc1b11422fc9a3543a4755d7e2385ffd3c/src/app/visits/visit.service.ts). It asks which clients could write that field before fetching the changed server revision. It then repeats the query after the update and compares the result with a clean build.

```sh
.venv/bin/python -m benchmarks.benchmark_history
```

| Observation | Before | After |
| --- | --- | --- |
| Indexed files processed | 221 | 6 |
| Date listed as required | No | Yes |
| Server operations accepting the field | 3 | 3 |
| Angular writers | addVisit, updateVisit | addVisit, updateVisit |

The two candidates match the reviewed write methods. The third server operation has no linked caller in this snapshot. The incremental result matched a clean rebuild. The prediction identifies payloads to inspect. It does not establish that either writer omitted a date or caused a failure. This single retrospective case uses the same application family as the direct-link benchmark.

The `field_impact` tool follows local JSON request references and top-level allOf composition back to client writers. It excludes response-only schema references. A true `listed_required` flag identifies an explicit required list entry in the traversed evidence. Absence can also indicate unsupported composition or incomplete coverage.

## How much source is reread?

Run `.venv/bin/python -m benchmarks.benchmark --pairs 5000 --queries 200 --repos 50`. Each publisher uses a unique topic and its consumer lives in the next repository. The fixture counts Git source blobs delivered to the indexer separately from files reindexed. Repository creation and commits fall outside refresh timings.

One local macOS arm64 run with Python 3.13 and 10,000 generated Python files produced the following results.

| Refresh | Source blobs read | Files reindexed | Sequential HEAD checks | Up to eight parallel HEAD checks |
| --- | ---: | ---: | ---: | ---: |
| First index | 10,000 | 10,000 | 2,494 ms | 2,274 ms |
| Same revisions | 0 | 0 | 291 ms | 83 ms |
| One changed publisher | 1 | 1 | 319 ms | 98 ms |

All 200 in-process queries returned only the intended endpoint. The 95th percentile was 0.082 ms with a warm database. This excludes MCP transport and agent reasoning. Each column represents one run, so treat these times as illustrative. Git still checks all 50 revisions. Only those checks run concurrently. A failed check aborts the refresh and preserves the previous snapshot. Compiler-backed projects can reread additional files within a changed compilation unit.

## Synthetic radio network

Run `.venv/bin/python -m benchmarks.benchmark_radio` offline and `.venv/bin/python -m unittest -v tests.test_benchmark_radio` for the regression tests. The [fixture and frozen labels](../benchmarks/benchmark_radio.py) model four repositories as separate filesystem folders in a temporary directory. The two snapshots are authored source strings. No Git history, network, running broker or application imports are needed.

The first index and queries finish before the replay writes the studio and display updates. Both move from `radio.live` to `radio.live.v2`. The archive remains on the old topic and metrics already listens on the new one.

| Studio publisher | Expected before | Expected after |
| --- | --- | --- |
| transmit | archive.record, display.announce | display.announce, metrics.tally |
| rehearsal | archive.preview | archive.preview |
| silence | none | none |
| relay | unsupported | unsupported |

Each forward traversal uses four hops and collects distinct subscriber identifiers from consumes edges. The benchmark compares exact publisher and subscriber pairs with hand-written expectations. Missing or extra pairs, missing scored publisher evidence, parse failures, truncation or disagreement with a fresh final index cause a nonzero exit. The report lists observations for relay separately because its caller chooses the topic at runtime. An empty observation there gives no evidence of safety.

A local run recovered 3/3 pairs with zero extras in each snapshot. The initial index, incremental refresh and clean rebuild processed 4, 2 and 4 files respectively. The final query results agreed. Three of four publishers were scored per snapshot. The unsupported publisher had no observed subscribers. The clean rebuild repeats the final case and adds no independent examples.

This regression uses a separate application from PetClinic and the scale generator. It measures Python literal-topic links in simulated history. It does not measure Git refresh, runtime delivery, prediction of edits or accuracy on independently reviewed production changes.

## Local model policy classification

[benchmark_agent.py](../benchmarks/benchmark_agent.py) creates eight synthetic cases varying conditions, explicit support, blocking, conflict, expiry, missing rules and unrelated capabilities. All cases use the same fictional service and question, plus 25 unrelated files. The scripted check exercises the MCP dispatcher without a model. For model evaluation, supply a trusted, locally cached MLX model directory and install mlx-lm in a separate environment.

```sh
python3 -m benchmarks.benchmark_agent
HF_HUB_OFFLINE=1 python3 -m benchmarks.benchmark_agent --model-path /path/to/local/model
```

One local run used mlx-lm 0.32.2 with Qwen3.6-35B-A3B-4bit, thinking disabled and a 48-token generation limit. Each case asks the model for exactly one policy label. Prompt tokens include the chat template.

| Context | Correct labels | Total input tokens |
| --- | ---: | ---: |
| All fixture source | 4/8 | 11,033 |
| Full change plan | 5/8 | 12,137 |
| Compact investigation | 8/8 | 6,154 |

The planner computes the policy status before the model reads it. Both plan formats include the decision. The result measures how accurately this model reports it, using a fixed tool selection. It does not measure autonomous discovery, grep performance, held-out project accuracy or PRAXIS incident diagnosis. The compact report used about 44% fewer prompt tokens than all fixture source in this run. Fewer unrelated files can reverse this saving. See the separate [shared gateway measurements](TEAM.md) for concurrency.

## Incident replay

Run `python3 -m benchmarks.benchmark_incidents`. The [fixture](../benchmarks/incidents.json) stores the expected outcomes separately from the [runner](../benchmarks/benchmark_incidents.py). Each row supplies a name, service, HTTP status, error type, exception type, expected decision, expected mechanism and optional trace variant. Supply another file with `--cases`. The runner converts synthetic OTLP records, builds a temporary index and calls the MCP dispatcher. A mismatch fails the command.

| Check | Local result |
| --- | ---: |
| Expected service on single-cause fixtures | 23/23 |
| Expected mechanism with evidence on those fixtures | 23/23 |
| Correct abstention and status on negative or ambiguous fixtures | 12/12 |

The positive fixtures place the responsible service in a child span. The negative cases include unknown errors, conflicting evidence, missing parents, a log from a different service, multiple failures and a healthy trace. These are implementation regressions developed alongside the rules. They do not score the causal correctness of prose, a specific faulty code change or the paper's incident benchmark. Independent production replay requires separate traces and labels collected without using the engine's output.

## PRAXIS labels and captured traces

The [PRAXIS artifact](https://doi.org/10.5281/zenodo.19247887) supplies 30 scenario labels and fault-injection scripts. The archive we inspected did not contain captured OTLP traces for those labels. Run this offline audit from the checkout with the extracted ground-truth file.

```sh
python3 -m benchmarks.benchmark_praxis /path/to/itbench-lite-ae/sre/ground_truths_all.json
```

The audit identified nine single-Service cases, seven pairs of Services, nine ConfigMaps, one Deployment plus Service, one Pod and three chaos resources. The current primary prediction can express only one service. These counts describe label coverage. They provide no accuracy estimate.

For replay, preselect a representative trace per scenario independently of the prediction. Index the [normalized telemetry](INVESTIGATION.md#bring-runtime-evidence-into-a-local-index) with the corresponding source snapshot. Supply a JSON file with a fixed mapping from telemetry service names to published group IDs and the captured trace IDs. Replace the illustrative trace below.

```json
{
  "services": {"recommendation": "recommendation-service-1"},
  "cases": [{"id": "401", "environment": "test", "trace": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}]
}
```

```sh
python3 -m benchmarks.benchmark_praxis /path/to/ground_truths_all.json \
  --db /path/to/snapshot.sqlite --captures /path/to/captures.json
```

The scorer sends only the trace and environment to `explain_root_cause`. It counts exact root groups with their kinds, reports abstentions and lists untested IDs. An unmapped prediction, a partial multi-root match or an abstention receives no credit. This strict measure omits alias expansion and prose grading. It cannot reproduce the paper's RCI or RCR numbers. The separate `python3 -m unittest tests.test_guided_investigation` regression checks the guided report against all 35 synthetic incident cases.
