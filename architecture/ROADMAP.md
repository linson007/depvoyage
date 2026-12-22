# Engineering roadmap

The goal is a defensible change plan before implementation. A working example demonstrates a supported case. A production readiness claim requires evidence from representative deployments.

| Milestone | Current implementation | Next acceptance test |
| --- | --- | --- |
| Compiler-backed call graph and cross-file flow | Syntax patterns and same-file Python calls | Follow an imported, renamed function across files, verify argument and return flow, then change its target and compare incremental and clean builds |
| Hierarchical slicing | Bounded graph traversal | Trace a value through nested decisions in both directions and verify unrelated statements are excluded |
| Business capability discovery | Keywords and declared aliases | Recover a capability from a paraphrase with no literal identifier match and explain the match without disclosing restricted sources |
| Federated identity | Local Unix peer identity | Verify issuer, audience, expiry and signing keys using a maintained library, deny unknown identities and apply the same evidence permissions across tools |
| Multi-repository evaluation | Generated publisher and consumer pairs | Measure retrieval against reviewed expectations for independently versioned projects, including negative cases, stale dependencies, latency and false positives |

## Verification

Run `.venv/bin/python -m unittest discover -v` from the repository root with the optional grammars installed. Run `.venv/bin/python benchmark.py --pairs 5000 --queries 200` for the synthetic baseline. Report the corpus and measurement method with each result. Real incidents and private repositories require independent permission to publish.
