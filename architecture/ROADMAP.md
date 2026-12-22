# Engineering roadmap

The goal is a defensible change plan before implementation. A working example demonstrates a supported case. A production readiness claim requires evidence from representative deployments.

| Milestone | Current implementation | Next acceptance test |
| --- | --- | --- |
| Agent change investigation | Both [cancellation workflow regressions](README.md#replay-the-cancellation-investigation) passed over stdio MCP on eight fictional files. Two consumers, 14 verified citations and one declared type conflict. Removing the staging observation disconnected tracking while preserving carrier cancellation | Evaluate whether an agent independently identifies the reservation restriction and missing carrier policy on a held-out request with independently labeled evidence |
| Compiler-backed call graph and cross-file flow | [TypeScript compiler](COMPILER.md) resolves renamed imports, argument and return dependencies. Scoped status counts unresolved TypeScript calls and samples up to 25 sites with digest-backed evidence. Tests cover mixed CR and CRLF evidence and raw analyzer sample positions. Python uses symbol tables, Java uses javac and Go uses go/types. Tests cover shadowed parameters, overloads, local packages and mixed-language rebuild parity. Go resolves explicit generic function calls. A declaration-only edit that turns a generic call into a slice lookup removes stale calls and flows and matches a clean rebuild | Test interface dispatch with multiple plausible implementations and extend scoped call diagnostics to Java and Go |
| Hierarchical slicing | [Directional slices](SLICES.md) group evidence by enclosing syntax. Python tests cover nested decisions, distinct true/false guards, overwritten simple locals, imported call results in annotated assignments and candidate definitions at joins | Track loop-carried local values and exclude paths terminated by early returns |
| Business capability discovery | [Scoped MiniLM evaluation](DISCOVERY.md#fictional-request-evaluation) retrieved 10/12 fictional targets in the top five and returned empty lists for 15/20 negatives at 0.25 | Tune the cutoff on separate calibration data and verify on independently labeled requests with mixed node types |
| Federated identity | [Federated gateway](IDENTITY.md) verifies signed access tokens and intersects grants. An offline simulated issuer tests key overlap, retirement, policy failures and recovery | Rehearse the documented rotation procedure with a staging provider and relay |
| Multi-repository evaluation | [Public two-repository regression](EVALUATION.md) with 31 expected method pairs and one historical field change, a synthetic scale benchmark and a [four-repository synthetic radio replay](EVALUATION.md#synthetic-radio-network) with frozen labels (3/3 pairs per snapshot, one runtime publisher unscored) | Evaluate a separate held-out application and historical changes with independent labels |

## Verification

Run `.venv/bin/python -m unittest discover -v` from the repository root with the optional grammars installed. Run `.venv/bin/python benchmark.py --pairs 5000 --queries 200` for the synthetic baseline. Report the corpus and measurement method with each result. Real incidents and private repositories require independent permission to publish.


## Mixed-language release check

Install the [optional compiler tools](COMPILER.md) and grammar pack. Run `.venv/bin/python -m unittest -v test_mixed` and confirm both tests run without skips. The fixture follows Java through Kafka to TypeScript and Python in two Git checkouts. Editing a TypeScript endpoint and renaming a Python module must refresh three files, remove the old module and avoid invoking Java and Go again. Eight tables must match a clean rebuild. Restricting the agent to the orders checkout must hide the other consumer, its evidence and its revision from `index_status`.
