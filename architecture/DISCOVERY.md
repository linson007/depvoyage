# Find a capability before you know its name

If you know a topic or function, start with the MCP tool `analyze_impact` or the CLI alias `depvoyage query`. If it only has a customer request, try `discover`. The second tool compares the meaning of short labels using a local model. It returns candidate entry points for the existing graph.

## Choose a search method

| Starting point | Use | What to check |
| --- | --- | --- |
| A known topic or function | `analyze_impact` (MCP) or `query` (CLI) | Check the matching entry point and cited callers |
| A customer phrase with little overlap with the code | `discover` | Verify the candidate label with `get_evidence` before using it |
| A symbol or topic from a provider report | `explore_dependencies` | Inspect source, revision and confidence with `provider_evidence` |
| A declared capability or ticket alias | `plan_business_change` | Confirm the selected capability and supply the applicable condition labels |

The `discover` tool ranks native labels. For [source search](CONTEXT.md#locate-code-and-request-small-slices), index with `--code --semantic` and use `search_code` with `--strategy semantic`, `hybrid` or `rerank`. This retains [supported source, configuration and schema files](CONTEXT.md#locate-code-and-request-small-slices). The [planner](PROVIDERS.md#business-capability-registry) matches terms and exact aliases, so a paraphrase found here may need an explicit `--capability` in the plan. Imported graph terms use keyword lookup. Live provider search is a separate [operator command](PROVIDERS.md#live-lookups).

## Try a paraphrase

Run from the project root using the Python 3.13 environment in the [setup guide](../README.md).

```sh
uv pip install -r requirements/semantic.txt
.venv/bin/python -m depvoyage.semantic fetch
.venv/bin/python -m depvoyage --db demo.sqlite index demo --semantic
.venv/bin/python -m depvoyage --db demo.sqlite discover "stop my shopping transaction"
.venv/bin/python -m depvoyage --db demo.sqlite expand_node "capability:order cancellation" --depth 6
```

The request and the capability name share no words. In the example, the model retrieves order cancellation alongside names such as cancel. An agent can call `get_evidence` with a match's path, line and digest to verify the label. It can then expand the node to inspect the implementation and integrations.

## Where the data goes

The explicit fetch command downloads the tokenizer and a quantized ONNX model from a pinned [MiniLM revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41). The loader checks both files against pinned SHA-256 digests. The cache is `.depvoyage/minilm` in a source checkout and `~/.cache/depvoyage/minilm` for an installed package. Set `DEPVOYAGE_CACHE` to choose the parent of the `minilm` folder. Model files are not distributed with the repository. After setup the encoder runs locally. No code, database or query is sent to a model provider.

- The indexer collects labels from capability, alias, service, route and topic nodes and from handlers found in code. It splits identifier words, embeds the labels and keeps vectors with the source paths in SQLite. Label discovery embeds those labels. With `--code --semantic`, source search also embeds retained chunk headers and bodies.
- Repeat `--semantic` during refresh and sync. Replacing or deleting a file invalidates its vectors. An index run without the flag clears vectors. A model revision change requires refreshing embeddings.
- Each query ranks visible labels using cosine similarity and returns up to five above a 0.25 cutoff. Folder grants apply before scoring. Scores indicate model similarity, not probability of impact. Names, scores and the threshold need validation on your vocabulary.
- Query cost grows with the number of visible label vectors. The implementation batches an exact scan of those vectors, with no repository reads. Use keyword search where that cost is too high. No matches or missing optional dependencies should trigger a targeted search, never an assumption of safety.

The [semantic tests](../tests/test_semantic.py) include a paraphrase, unrelated request, deletion and folder restriction. The model tests run only with the optional packages and artifacts installed.

## Fictional request evaluation

Run `.venv/bin/python -m benchmarks.benchmark_discovery` from the checkout with the verified local artifacts and semantic dependencies already present. The command prints JSON with the model revision, counts, requests, expected nodes, one-based ranks and scored candidates. It uses temporary files and in-memory SQLite databases. It never fetches weights.

[The benchmark](../benchmarks/benchmark_discovery.py) indexes ten travel and ten payroll capabilities together. Only the catalog enters the index. Each folder grant gets a fresh copy of that index and the same 16 requests through `discover`. Twelve requests have one manually assigned target each. Each counts once as a positive and once as a negative under the other grant. Four unsupported requests count twice each. A positive succeeds when the exact node appears within the stated rank. A negative succeeds only on an empty list. A hidden node, wrong source path or line, or unverifiable digest fails the run.

Two historical local runs with the pinned model gave the same counts. The benchmark prints the result JSON, and the [regression test](../tests/test_benchmark_discovery.py) checks minimum coverage.

| Measure | Result |
| --- | --- |
| Expected node first | 7/12 |
| Expected node in first five | 10/12 |
| Empty when target hidden | 9/12 |
| Empty for unsupported request | 6/8 |

Both positive misses returned nothing for flying home a day later and finding a suitcase missing from the carousel. The airline job request returned candidates under both grants. All five negative cases with results cited visible capabilities.

These fictional cases are independent of the demo and semantic unit-test examples. The catalog and judgments were written together without external reviewers. The small sample, repeated requests across grants and capability-only labels limit generalization to real repositories with mixed node types. The counts measure retrieval only. They do not establish a production cutoff or downstream impact accuracy.
