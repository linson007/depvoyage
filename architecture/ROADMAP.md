# Engineering roadmap

The goal is a defensible change plan before implementation. A working example demonstrates a supported case. A production readiness claim requires evidence from representative deployments.

| Milestone | Current implementation | Next acceptance test |
| --- | --- | --- |
| Compiler-backed call graph and cross-file flow | [TypeScript compiler](COMPILER.md) resolves renamed imports, argument and return dependencies. Python resolves direct imports and simple arguments with symbol tables. Deletions and shadowed parameters are tested | Java overload selection and argument flow now use javac. Add compiler-backed evidence for Go, preserve access boundaries and compare incremental results to clean builds |
| Hierarchical slicing | [Directional slices](SLICES.md) group evidence by enclosing syntax. Tested nested decisions in both directions | Distinguish mutually exclusive branch effects and overwritten definitions |
| Business capability discovery | [Local MiniLM ranking](DISCOVERY.md) with citations, no-overlap paraphrase and access tests | Measure top-five retrieval on independent business requests and tune the cutoff |
| Federated identity | [Federated gateway](IDENTITY.md) verifies signed access tokens and intersects grants. Tested with temporary keys | Validate a staging provider and operator key rotation procedure |
| Multi-repository evaluation | [Public two-repository regression](EVALUATION.md) with 31 expected method pairs and one historical field change, plus a synthetic scale benchmark | Evaluate a separate held-out application and historical changes with independent labels |

## Verification

Run `.venv/bin/python -m unittest discover -v` from the repository root with the optional grammars installed. Run `.venv/bin/python benchmark.py --pairs 5000 --queries 200` for the synthetic baseline. Report the corpus and measurement method with each result. Real incidents and private repositories require independent permission to publish.
