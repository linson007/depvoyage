# How to inspect a dependency slice

A developer changing the warehouse integration might ask which values or decisions can reach the release endpoint. An agent can start with a known URL and trace backward.

```sh
.venv/bin/python engine.py --db demo.sqlite index demo --typescript
.venv/bin/python engine.py --db demo.sqlite code_slice "url:https://wms.example/release" backward
.venv/bin/python engine.py --db demo.sqlite code_slice "value:python:warehouse/release.py.release:event.quantity" forward
```

The first query leads from the HTTP call to the function that sent it, the call inside the confirmation check and the inputs to that call. The second starts from the quantity field and traces candidate downstream effects. Both run entirely against the index.

```mermaid
flowchart TD
    subgraph F["release(event)"]
      A["event.quantity"] --> B["quantity"]
      subgraph G["if event.confirmed"]
        C["release_stock(quantity)"]
      end
      B --> C
    end
    C --> D["release_stock"]
    D --> E["POST to WMS"]
```

## Reading the result

- `evidence` lists code relationships and their locations. Pass the path, line and digest to `get_evidence` to read the indexed excerpt.
- `regions` groups those facts by file, then enclosing code ranges. Each `facts` array contains zero-based positions in `evidence`. A range supplies context. Only the cited lines are evidence.
- This tool excludes configuration, manifest, runtime and Markdown links. Use `expand_node` when you want to cross those boundaries. Use `find_path` when you know both endpoints.

The [PRAXIS paper](https://arxiv.org/pdf/2512.22113) motivates navigating code at several levels. DepVoyage currently uses syntax ranges, including functions and nested branches, and a bounded dependency walk. It does not prove single-entry or single-exit properties, distinguish all paths through a branch or account for every assignment. Source lines can contain multiple expressions. The result is a candidate slice for review.
