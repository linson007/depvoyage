# Engineering roadmap

The goal is a defensible change plan before implementation. A working example demonstrates a supported case. A production readiness claim requires evidence from representative deployments.

| Milestone | Current implementation | Next acceptance test |
| --- | --- | --- |
| Compiler-backed call graph and cross-file flow | [TypeScript compiler](COMPILER.md) resolves renamed imports, argument and return dependencies. Deletions tested against a clean build | Extend equivalent cross-file evidence to Python and validate shadowed imports |
| Hierarchical slicing | [Directional slices](SLICES.md) group evidence by enclosing syntax. Tested nested decisions in both directions | Distinguish mutually exclusive branch effects and overwritten definitions |
| Business capability discovery | [Local MiniLM ranking](DISCOVERY.md) with citations, no-overlap paraphrase and access tests | Measure top-five retrieval on independent business requests and tune the cutoff |
| Federated identity | Local Unix peer identity | Verify issuer, audience, expiry and signing keys using a maintained library, deny unknown identities and apply the same evidence permissions across tools |
| Multi-repository evaluation | Generated publisher and consumer pairs | Measure retrieval against reviewed expectations for independently versioned projects, including negative cases, stale dependencies, latency and false positives |

## Verification

Run `.venv/bin/python -m unittest discover -v` from the repository root with the optional grammars installed. Run `.venv/bin/python benchmark.py --pairs 5000 --queries 200` for the synthetic baseline. Report the corpus and measurement method with each result. Real incidents and private repositories require independent permission to publish.
