# Find a capability before you know its name

If an agent knows a topic or function, start with `query`. If it only has a customer request, try `discover`. The second tool compares the meaning of short labels using a local model. It returns candidate entry points for the existing graph.

## Try a paraphrase

Run from the project root using the Python 3.13 environment in the [setup guide](../README.md).

```sh
uv pip install -r requirements-semantic.txt
.venv/bin/python semantic.py fetch
.venv/bin/python engine.py --db demo.sqlite index demo --semantic
.venv/bin/python engine.py --db demo.sqlite discover "stop my shopping transaction"
.venv/bin/python engine.py --db demo.sqlite expand_node "capability:order cancellation" --depth 6
```

The request and the capability name share no words. In the example, the model retrieves order cancellation alongside names such as cancel. An agent can call `get_evidence` with a match's path, line and digest to verify the label. It can then expand the node to inspect the implementation and integrations.

## Where the data goes

The explicit fetch command downloads the tokenizer and a quantized ONNX model from a pinned [MiniLM revision](https://huggingface.co/sentence-transformers/all-MiniLM-L6-v2/tree/1110a243fdf4706b3f48f1d95db1a4f5529b4d41). The loader checks both files against pinned SHA-256 digests. Store the files in the ignored `.depvoyage/minilm` folder. Model files are not distributed with the repository. After setup the encoder runs locally. No code, database or query is sent to a model provider.

- The indexer collects labels from capability, alias, service, route and topic nodes and from handlers found in code. It splits identifier words, embeds the labels and keeps vectors with the source paths in SQLite. It does not embed raw source or documentation.
- Repeat `--semantic` during refresh and sync. Replacing or deleting a file invalidates its vectors. An index run without the flag clears vectors. A model revision change requires refreshing embeddings.
- Each query ranks visible labels using cosine similarity and returns up to five above a 0.25 cutoff. Folder grants apply before scoring. Scores indicate model similarity, not probability of impact. Names, scores and the threshold need validation on your vocabulary.
- Query cost grows with the number of visible label vectors. The implementation batches an exact scan of those vectors, with no repository reads. Use keyword search where that cost is too high. No matches or missing optional dependencies should trigger a targeted search, never an assumption of safety.

The [semantic tests](../test_semantic.py) include a paraphrase, unrelated request, deletion and folder restriction. The model tests run only with the optional packages and artifacts installed.
