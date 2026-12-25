# Release and production readiness

DepVoyage is a developer preview for local use and controlled pilots. A passing build covers packaging and selected behavior. A production decision also needs evidence from the target environment.

## What the repository checks

| Check | Evidence | Remaining limit |
| --- | --- | --- |
| Installability | [Package job](../.github/workflows/test.yml) builds a source archive and wheel. [Isolated smoke test](../scripts/check_dist.py) installs the wheel, checks assets and commands, indexes twice and queries MCP after removing the example sources. | Optional compilers and model files need separate provisioning. |
| Correctness | [Tests](../tests) cover extraction, queries, gateway restrictions, identity, synchronization and incident analysis. | Candidate dependencies and incident rankings require human review. Measure false positives and missed links on representative changes. |
| Capacity | [Team workload](TEAM.md) exercises synthetic identities, concurrent queries and grant changes. | The [CI run](../.github/workflows/test.yml#L42) with 550 identities uses 16 clients. It cannot establish capacity for 550 simultaneous requests. |

## Before expanding a pilot

1. Assign service and data owners. Review [security boundaries](../SECURITY.md) and classify each source. Restrict index, backup, audit and report access. Verify a revoked user loses access across every replica and an unauthorized user receives no evidence.
2. Follow [operations](OPERATIONS.md) in staging with the intended identity provider, transport and replica topology. Simulate a failed publication and a missing replica. Restore a backup and verify query results and grants. Record recovery time and data loss against agreed targets.
3. Replay a representative mix of MCP queries while indexing and rotating grants. Measure tail latency, error rate, memory, disk usage and snapshot age under expected peak concurrency. Agree on limits and alerts with the service owner before rollout.
4. Pin the reviewed artifact and tool versions. Rebuild incompatible indexes from source. Rehearse rollback with the previous binary and its matching snapshot. Record the version, test results, unresolved risks and rollout owner.

Keep the pilot limited until these checks pass. See [evaluation](EVALUATION.md) for measured workloads and [the roadmap](ROADMAP.md) for planned work.
