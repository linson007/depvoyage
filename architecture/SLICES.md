# How to inspect a dependency slice

A developer changing the warehouse integration might ask which values or decisions can reach the release endpoint. An agent can start with a known URL and trace backward.

```sh
.venv/bin/python -m depvoyage --db demo.sqlite index demo --typescript
.venv/bin/python -m depvoyage --db demo.sqlite code_slice "url:https://wms.example/release" backward
.venv/bin/python -m depvoyage --db demo.sqlite code_slice "value:python:warehouse/release.py.release:event.quantity" forward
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

## From a provider link to a code slice

Start with `explore_dependencies` to inspect a call across native, Graphify and Repowise sources. Use the exact native symbol in `code_slice` to inspect the values and decisions that reach it. A provider-only relationship can appear in the combined view without a corresponding native slice. Check the original citation and [compiler setup](COMPILER.md) if the path ends there. Use [business planning](PROVIDERS.md#agent-interface) to follow the same workflow into partner constraints.

## Reading the result

- `evidence` lists code relationships and their locations. Pass the path, line and digest to `get_evidence` to read the indexed excerpt.
- `regions` groups those facts by file, then enclosing code ranges. Each `facts` array contains zero-based positions in `evidence`. A range supplies context. Only the cited lines are evidence.
- This tool excludes configuration, manifest, runtime and Markdown links. Use `expand_node` when you want to cross those boundaries. Use `find_path` when you know both endpoints.

The [PRAXIS paper](https://arxiv.org/pdf/2512.22113) motivates navigating code at several levels. The code_slice tool uses syntax ranges, including functions and nested branches, and a bounded dependency walk. It does not prove single-entry or single-exit properties, distinguish all paths through a branch or account for every assignment. Source lines can contain multiple expressions. The result is a candidate slice for review. For Python, [inspect_flow](INVESTIGATION.md#what-the-flow-graph-establishes) separately verifies region boundaries on a bounded statement graph.

## Python local values

After refreshing the index, a repeated local write such as `price = price + tax` reads the previous value and defines a new one. Its node ends in `price@line.column` using the target's one-based line and zero-based AST byte offset. Parameters keep their original input nodes. Single writes to non-parameters keep the original name. Start from an effect to find the definitions reaching that use.

A guard ends in `:true` or `:false` after the test line. Input edges cite the test and `controls` edges cite the guarded statement. An `elif` nests under the preceding false guard. After a branch the slice keeps both possible writes, including the incoming value if an arm skips the write.

Loops combine the writes that can reach each read, including values that survive a zero-iteration path. Unpacking preserves positions when the analyzer can verify the source shape. Unsupported constructs use conservative scope-wide dependencies. Use the [extraction reference](#python-extraction-reference) to check a specific pattern.

See the engineering appendix for [python local-value regression cases](REGRESSIONS.md#python-local-value-regression-cases).

## Python extraction reference

See the engineering appendix for [python extraction regression cases](REGRESSIONS.md#python-extraction-regression-cases).
