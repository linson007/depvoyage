# Measuring agent context

## Spring localization experiment

The [recorded experiment snapshot](https://github.com/linson007/depvoyage/blob/be9554f/benchmarks/spring_shadow_results.json) was checked in on 24 December 2026. It covers 80 trials on [Spring PetClinic microservices](https://github.com/spring-petclinic/spring-petclinic-microservices/tree/d7f2bb11fb82f8d9de7ce894f920fa8ca5dfda63). The [five questions](../benchmarks/spring_shadow.json) cover four cross-service file sets and one absent endpoint. Each trial had five turns including the answer. An exact result requires the complete expected file set with no extras. The [recorded runs](../benchmarks/spring_shadow_results.json) also include positive File@5, tokens, latency and action choices.

| Available tools | Model chose first action | Supplied first lookup | Mean tokens with supplied lookup |
| --- | ---: | ---: | ---: |
| Literal | 2/5 | 2/5 | 1,748 |
| BM25 | 4/5 | 3/5 | 2,960 |
| Semantic | 4/5 | 4/5 | 3,130 |
| Hybrid | 3/5 | 4/5 | 3,590 |
| Native graph | 4/5 | 5/5 | 2,341 |
| Native + Graphify | 4/5 | 5/5 | 5,209 |
| Native + Repowise | 4/5 | 5/5 | 3,087 |
| Native + both | 4/5 | 5/5 | 4,276 |

With free choice the local model never called the graph. Two incomplete trials counted as failures. In the second condition the first action used a path substring from the question and spent one turn. The graph arms used one hop of `explore_dependencies`. All graph arms could also read pages, search literal substrings and request lexical search. The literal baseline uses the index's line scanner. Restricted lexical search ranks by local overlap. These runs preceded the separate `locate_code` tool. The sample is too small to establish a general provider advantage. Start with native and measure any provider on the tasks where its additional evidence matters.

### Direct route lookup after the experiment

A separate replay of the same five questions through `locate_code` used the updated extractor and no model. Native matched all five expected file sets. Combined returned all expected files and added a JavaScript client to the controller-only question. Filtering that query with `--kind implementations` returned just the controller. The broader file inventory included profile files and admitted 1,069 Graphify links and 47 Repowise links. These numbers belong to the direct replay, separate from the recorded model trials.

### Repeat the comparison

1. Check out the pinned tree as `petclinic` under an isolated workspace. To initialize the Repowise workspace, the experiment also included a second Git checkout named `contracts` with an empty OpenAPI paths object. The folder grant excluded this second checkout.
2. Prepare the [local embedding model](DISCOVERY.md). Index the workspace with `--git --code --semantic`. For provider arms follow the [export and import guide](PROVIDERS.md). The run used Graphify 0.9.132 with `graphify extract . --code-only` and Repowise 0.65.0 with `repowise init . --no-prose --no-editor-setup --yes --embedder mock`. The operator attested Graphify's exact snapshot. There were 1,021 active Graphify links and 47 active Repowise links. Review skipped records and extraction warnings before drawing conclusions.
3. Set `MODEL_URL` to the approved chat API base ending in /v1 and `DEPVOYAGE_MODEL_TOKEN` if needed. We used a local Qwen3.6-35B-A3B-Q4_K_M model with reasoning disabled and alias `local-review`. Run once as shown and once with `--first-lookup`. Seed 42 controls arm order. The CLI exits 2 if any trial is incomplete. For native-only testing omit the three provider arms.

```sh
python3 -m benchmarks.benchmark_shadow benchmarks/spring_shadow.json --db "$DB" \
  --allow petclinic --endpoint "$MODEL_URL" --model local-review --turns 5 --seed 42 \
  --arm literal --arm bm25 --arm semantic --arm hybrid --arm native \
  --arm native+graphify --arm native+repowise --arm combined
```

## Build cases from your own history

The public tests cannot tell you how well DepVoyage works on your code. `benchmark_cases` proposes cases from your Git history for your team to review.

```sh
python3 -m benchmarks.benchmark_cases mine "$REPO" --after 2026-01-01 > cases.json
python3 -m benchmarks.benchmark_cases pairs cases.json > pairs.json
```

`mine` pairs each fix with the commit that probably caused it and a clean commit of similar size. The suspected cause comes from `git blame` and is often wrong. Check each case against the incident, list its `expected` findings, then set `reviewed` to true. `pairs` stops if no case is reviewed or a reviewed case has no expected findings.

### Results on public Java projects

These are development checks, not a general accuracy claim. [The recorded results](../benchmarks/java_cases_results.json) list every revision and missed link.

| Project | Service links found | Wrong or test-only | Used for tuning |
| --- | ---: | ---: | --- |
| train-ticket | 85 of 90 | 2 | Yes. It was 33 before private URL helpers were followed |
| mall-swarm | 5 of 5 | 0 | No |
| piggymetrics | 0 of 6 | 0 | No. Three expected links are not calls. Three are missed because of Spring Cloud Config |

We also tried to predict which files were edited in the same commit, starting from one of them. Searching for the class name did better than following direct calls.

| Project | Files to find | Direct calls: correct of suggested | Text search: correct of suggested |
| --- | ---: | ---: | ---: |
| PetClinic, 12 commits | 130 | 4 of 11 | 19 of 51 |
| Apollo, 3 commits | 28 | 3 of 30 | 7 of 39 |

Files edited together do not always depend on each other. Use both search and the graph when you look for related files.

## Historical review pairs

Use `python3 -m benchmarks.benchmark_regressions "$REPO" --fix "$FIX_SHA"` to inspect changed paths and blame deleted lines on the fix's first parent. Pure additions have no blame candidates. Moves, formatting and intervening changes can mislead attribution. Manually verify against linked incidents, reversions and PRs. Select a distinct reviewed clean control for every regression. Use full commit IDs and an exhaustive set of expected path and category pairs.

```json
[{"fix":"FIX_SHA","introduced":"INTRO_SHA","clean":"CLEAN_SHA","expected":[{"path":"api.py","category":"removed_route"}]}]
```

Run `python3 -m benchmarks.benchmark_regressions "$REPO" --pairs pairs.json --after "$CUTOFF_EPOCH"`. The exclusive commit time cutoff applies to all three commits. Set it after the model training period. The runner compares first-parent snapshots without checking out code, requires the introduction to be an ancestor of the fix, and reports native candidate precision and recall, unmatched findings and false alarms on clean controls. A path and category count once per review. Use [outcome scoring](CONTEXT.md#evaluate-retrieval-and-outcomes) for independently labeled model drafts and human controls.

## Follow up on review drafts

Save the initial shadow report. Repeat the [graded review](CONTEXT.md#filter-review-suggestions-in-shadow-mode) five times against the final head with the same base, configuration and feedback. Run the following on those private reports.

```sh
python3 -m benchmarks.benchmark_followup initial.json final1.json final2.json final3.json final4.json final5.json --checkouts "$CHECKOUTS"
```

The addressed proxy counts a draft if its path, category and relationship are absent from verified candidates in all five final runs. The runner rejects inconsistent pins, configuration changes, parse errors, skips and abstentions. Omitting `--checkouts` skips the line comparison. With trusted Git history, outdated measures changes to the cited head line. Base-only citations and generated artifacts lack that measure. Renames can affect both results. A repeated model response can be correlated across runs. Review usefulness and causal resolution still need independent labels.

## Incident replay

Run `python3 -m benchmarks.benchmark_incidents` for the 35 synthetic OTLP controls. For historical data, prepare the corresponding [deployed snapshot](CONTEXT.md#choose-the-right-revision) with the traces in scope. Run `python3 -m benchmarks.benchmark_incidents --db "$DB" --cases labels.json` once per snapshot. Use independent incident labels and include quiet traces with visible successful spans. Missing telemetry cannot count as a correct abstention.

```json
[
  {"id":"incident-01","environment":"prod","trace":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa","status":"likely","service":"warehouse","cause":"timeout"},
  {"id":"quiet-01","environment":"prod","trace":"bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb","status":"no_observed_failure","cause":null}
]
```

Keep these labels and reports private. Start with offline evaluation, log suggestions silently on consenting teams, then compare against human controls with randomized assignment before expanding. Track per-category usefulness, addressed and outdated rates, false alarms, cost and latency. Public fixtures cannot establish production outcomes.

### Replay across deployments and collect feedback

Use [named views](CONTEXT.md#named-views-and-rolling-deployments) with `python3 -m benchmarks.benchmark_incidents --views views.json --cases labels.json`. Add `"view":"blue"` to each example label and `"prefix":"warehouse/"` to each confirmed cause for the corresponding checkout. Include at least one quiet control per view. The runner checks snapshot pins and the labeled service's visible trace revision. Keep independent ground truth separate from the results.

For historical regression pairs, add `--guards` to `benchmark_regressions` to score comparison changes and false alarms using the same cutoff. Label those changes independently before replay. For human outcomes, run `benchmark_followup` as above and use the emitted comment IDs to join an exported JSON array through `--outcomes outcomes.json`.

```json
[{"id":"ID_FROM_RUN","useful":true,"correct":true,"resolved":false}]
```

The summary includes explicit labels alongside the five-run addressed proxy and optional Git line changes. Save the returned `feedback` array as input to `depvoyage.review --feedback`. Only useful votes enter category suppression. Missing labels stay unknown.

## Retrieval and capacity experiments

Build one fixed and one region-aligned snapshot of the pinned PetClinic fixture. Use the same checkout prefix and local model for both.

```sh
python3 -m depvoyage --db fixed.sqlite index "$CHECKOUTS" --git --code --semantic
python3 -m depvoyage --db aligned.sqlite index "$CHECKOUTS" --git --code --semantic --region-chunks
for db in fixed.sqlite aligned.sqlite; do
  python3 -m benchmarks.benchmark_context benchmarks/spring_shadow.json --db "$db" \
    --strategy guided --strategy bm25 --strategy semantic --strategy hybrid --strategy rerank
  python3 -m benchmarks.benchmark_rank "$db" benchmarks/spring_shadow.json --allow petclinic
done
python3 -m benchmarks.benchmark_capacity --repos 200 --clients 16 --requests 400
```

The guided strategy calls `locate_code`. The model-driven `benchmark_shadow` also accepts `--arm guided`. The ranking experiment builds eight in-memory hash tables over visible vectors only. It compares approximate and exact chunk neighbors, then fits a linear reranker on other questions' hybrid candidates while holding one question out. File scores count only eligible positive questions. This small experiment cannot estimate performance on independent repositories.

The [recorded replay](../benchmarks/context_pilot_results.json) counted a hit when all required files appeared in the first five results. The fifth question tests absence and is excluded from File@5.

| Chunk boundaries | Chunks | BM25 | Semantic | Hybrid | Fixed reranker | Learned reranker | Approximate chunk recall@5 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Fixed | 354 | 1/4 | 3/4 | 4/4 | 4/4 | 4/4 | 16% |
| Named regions | 484 | 2/4 | 3/4 | 4/4 | 4/4 | 4/4 | 12% |

Direct guided lookup returned the expected file sets on all five questions with both chunk modes. Three queries flagged truncated exploration, so a matching answer does not establish exhaustive coverage. No model selected the tools in this replay. Approximate search and learned ranking remain experimental. On the separate curated five-repository fixture without the TypeScript compiler, native recovered 5/6 links, native with Graphify 6/6, native with Repowise 5/6 and combined 6/6. Neither negative probe was reported in these runs. See [provider setup](PROVIDERS.md).

The capacity command creates temporary one-file Git checkouts. It measures cold and unchanged refresh, one edit, parallel scoped search and file reads, then backup restoration and a read check. One local run with 200 repositories verified 400 sessions at 16 clients. Cold indexing took 3.11 s, unchanged refresh 269 ms, one edit 308 ms and p99 reads 49.7 ms. The tiny database restored in 1.3 ms. A separate synchronized mixed gateway run verified 550 requests at 32 clients with p99 of 155 ms. These are local observations on small fixtures.

For an existing snapshot use `python3 -m benchmarks.benchmark_capacity --db "$DB" --workload workload.json --allow orders --clients 8 --limits limits.json`. The read-only mode issues one query per workload entry, checks any exact expected path sets, and skips index writes and restoration.

```json
[{"tool":"index_status"},{"tool":"search_code","arguments":{"query":"order_limit"},"expected_paths":["orders/api.py"]}]
```

Supply operator-selected upper bounds as a JSON object, for example `{"p99_ms":250,"refresh_age_ms":120000}`. A missed threshold exits nonzero. Refresh age measures time since index completion. Verify deployment currency separately. Any query error or unexpected file set fails the run. Use [readiness checks](READINESS.md) for real workload selection, availability monitoring and recovery objectives.
