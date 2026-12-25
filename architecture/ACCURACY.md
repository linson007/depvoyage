# Accuracy and limitations

Use these results to decide which evidence needs inspection. Each row measures a different task.

| Evaluation | What was measured | Limits |
| --- | --- | --- |
| [Public HTTP study](EVALUATION.md) | 31 expected method pairs and a historical field change | Development regression on one application |
| [Language checks](PUBLIC_BENCHMARK.md) | Direct calls in seven public projects | Compiler and syntax coverage vary |
| [Additional Python sites](../benchmarks/fresh_sites.json) | 9 of 10 labeled calls found and 0 of 10 named distractors linked | Selected sites in h11 and packaging. A constructor was missed |
| Synthetic ambiguity check | 100 of 100 intended HTTP pairs, zero unexpected pairs, zero links for 100 unknown hosts and 100 ambiguous imports | Generated repetition of the same route and package name |

Run `python3 -m benchmarks.benchmark_abstention` for the synthetic check. The Python package fallback considers multi-part absolute imports with a unique matching definition. It does not execute imports, evaluate the installed package environment or infer dynamic exports. One-hop re-exports and simple constructor fields have limited support.

A node listed in `unknown_nodes` or queried with status `unknown_node` is absent from the visible index. Inspect `search_incomplete` for traversal limits and `output_truncated` for clipped conflict evidence. Missing links never establish safety. Check parser errors, active compilers, revision and folder grants before acting.

These samples do not estimate precision on a new organization. A stronger study needs independent reviewers to label unseen repositories, expected links and expected abstentions before predictions are inspected.
