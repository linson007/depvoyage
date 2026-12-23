# Measuring agent context

## Spring localization experiment

We ran 80 trials on [Spring PetClinic microservices](https://github.com/spring-petclinic/spring-petclinic-microservices/tree/d7f2bb11fb82f8d9de7ce894f920fa8ca5dfda63). The [five questions](../benchmarks/spring_shadow.json) cover four cross-service file sets and one absent endpoint. Each trial had five turns including the answer. An exact result requires the complete expected file set with no extras. The [recorded runs](../benchmarks/spring_shadow_results.json) also include positive File@5, tokens, latency and action choices.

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
