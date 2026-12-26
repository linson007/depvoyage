# Release and production readiness

DepVoyage is a developer preview for local use and controlled pilots. A passing build covers packaging and selected behavior. A production decision also needs evidence from the target environment.

## What the repository checks

| Check | Evidence | Remaining limit |
| --- | --- | --- |
| Installability | [Package job](../.github/workflows/test.yml) builds a source archive and wheel. [Isolated smoke test](../scripts/check_dist.py) installs the wheel, checks assets and commands, indexes twice and queries MCP after removing the example sources. | Optional compilers and model files need separate provisioning. |
| Correctness | [Tests](../tests) cover extraction, queries, gateway restrictions, identity, synchronization and incident analysis. | Candidate dependencies and incident rankings require human review. Measure false positives and missed links on representative changes. |
| Capacity | [Team workload](TEAM.md) exercises synthetic identities, concurrent queries and grant changes. | The [CI run](../.github/workflows/test.yml#L42) with 550 identities uses 16 clients. It cannot establish capacity for 550 simultaneous requests. |

## Measure the review workflow

Run these from the checkout in separate processes. The guided Commerce replay compares full and compact stdio listings and verifies two subscriber citations by digest. It reports wire bytes and elapsed time, excluding model reasoning. The inventory runs add mixed-language paths, ownership and synthetic history directly to SQLite, then measure private dashboard reads and verify snapshot consistency across a concurrent commit. They exclude parsing, network and browser layout. The private dashboard retains one filtered file ordering per reader so subsequent pages with the same filters reuse that work. A committed change or database replacement clears it. Live Git status and maintenance reports bypass it. Compare first and warm filter timings separately.

```sh
python3 -m benchmarks.benchmark_review
python3 -m benchmarks.benchmark_review --files 10000
python3 -m benchmarks.benchmark_review --files 100000
python3 -m benchmarks.benchmark_pages --services 5000 --rounds 5
```

The last command generates one topic with an independent subscriber file per service in memory. It compares every page, including membership details and digests, between separate impact queries and the local PR iterator. It alternates execution order and reports median total read time. Database setup, HTTP, discovery of changed contracts and report formatting are outside the timing.

For a starting list, run `python3 -m benchmarks.benchmark_cases mine /path/to/repository --after 2026-01-01 --count 25` on an approved local history. Confirm the proposed pairs independently. Before measuring adoption, freeze 20–30 historical changes across teams. Include genuine no-impact cases, duplicate route names, missing parsers and dynamic calls. Have owners label callers, owners, tests and expected unknowns without seeing predictions. Hold back those labels from reviewers. Rotate editor search, ordinary agent search, compact MCP and full MCP across comparable tasks. Track setup time, time to first verified external caller, omitted and incorrect callers, unsupported assurances and reviewer corrections. Record model, tool, grant and snapshot versions. Keep the study private and advisory. Synthetic latency cannot establish reviewer productivity.

## Before expanding a pilot

1. Assign service and data owners. Review [security boundaries](../SECURITY.md) and classify each source. Restrict index, backup, audit and report access. Verify a revoked user loses access across every replica and an unauthorized user receives no evidence.
2. Follow [operations](OPERATIONS.md) in staging with the intended identity provider, transport and replica topology. Simulate a failed publication and a missing replica. Restore a backup and verify query results and grants. Record recovery time and data loss against agreed targets.
3. Replay a representative mix of MCP queries while indexing and rotating grants. Measure tail latency, error rate, memory, disk usage and snapshot age under expected peak concurrency. Agree on limits and alerts with the service owner before rollout.
4. Pin the reviewed artifact and tool versions. Rebuild incompatible indexes from source. Rehearse rollback with the previous binary and its matching snapshot. Record the version, test results, unresolved risks and rollout owner.

Keep the pilot limited until these checks pass. See [evaluation](EVALUATION.md) for measured workloads and [the roadmap](ROADMAP.md) for planned work.
