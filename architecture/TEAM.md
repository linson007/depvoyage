# Evaluating a shared index for 500 or more developers

A team of 550 developers can have a few active requests or hundreds arriving together. Test both. The current design serves local OS accounts through a Unix socket on one Linux or macOS host. It has a single SQLite writer. Remote developers need an existing managed workspace or a relay on that host. The [operations guide](OPERATIONS.md) covers remote access over SSH, startup failover and publishing independently built indexes. There is no distributed writer.

## Preparing a pilot

1. Pick one trust boundary and one environment per index. Use a dedicated service account, local storage and a private database directory. Follow the [gateway](../GATEWAY.md) and [identity](IDENTITY.md) setup. Each request receives the intersection of its OS and token grants. When federating users behind one UID, retain the identity provider's logs for subject attribution. Gateway logs contain the UID and omit the subject.
2. Rebuild a separate index before switching clients to a new schema. Use `depvoyage-sync --wal` for concurrent reads and refreshes. WAL is persistent and creates sidecar files. Keep them under the same access controls as the database. Use SQLite's online backup API for live backups. Rehearse restoring a snapshot and replaying Git refreshes with fresh policies.
3. Start with the default 16 active handlers. The requested socket backlog is 1,024 and the OS may cap it. A relay retries connection admission with jitter for up to 30 seconds before sending its message. It never resends after writing. A SQLite progress callback interrupts long queries after approximately 20 seconds of processing. It cannot impose a wall-clock deadline on Python code or blocked I/O.
4. Monitor audit outcomes, `duration_ms`, client-side queueing, refresh age, parse errors, memory, disk use and WAL growth. Audit timing starts at authorization and excludes the connection queue. Check token expiry, policy revocation, missing grants, stale exports and interrupted refreshes with test accounts.
5. Roll out by team. Compare burst and sustained latency with your service objectives. Require zero out-of-scope results and reconcile every tool response with the audit. Pause rollout on access errors or unexplained evidence gaps. If one host cannot meet the agreed latency at peak traffic, partition by trust boundary and capacity. Each partition has independent evidence coverage.

## Reproduce locally

The harness uses the actual Unix gateway, one OS UID, distinct signed JWT subjects, 55 team grants, a disposable key and a local WAL database. It checks returned evidence paths and audit totals. Credentials and test data stay in a temporary directory. The full burst needs sufficient thread and descriptor limits. CI uses 16 client threads for portability.

```sh
.venv/bin/python -m pip install -r requirements/identity.txt
.venv/bin/python -m benchmarks.benchmark_team --users 550 --clients 32 --duration 14400 --interval 60
.venv/bin/python -m benchmarks.benchmark_team --users 550 --clients 550 --mixed --extra 100
.venv/bin/python -m benchmarks.benchmark_team --users 550 --clients 550 --mixed --extra 100 --duration 14400 --interval 120
.venv/bin/python -m benchmarks.benchmark_team --users 550 --teams 55 --clients 64 --mixed --rotate-grants --duration 9900 --interval 60
.venv/bin/python -m benchmarks.benchmark_team --users 1000 --clients 96 --teams 100 --mixed --extra 100 --duration 180 --interval 1
.venv/bin/python -m benchmarks.benchmark --pairs 5000 --repos 100 --queries 500
```

Each round submits one request per identity while a writer refreshes the index. The first round synchronizes the first group of client threads at a barrier. Subsequent rounds use the thread pool without a start barrier. `--clients` is an upper bound. Mixed requests rotate by identity through dependency expansion, Python control flow, change investigation and incident triage. The expanded fixture starts with 5,665 files across 55 folders, including 5,500 unrelated Python files. Each user sees one team. Real organizations may have wider grants, larger graphs, slower filesystems and more expensive queries.

The separate Git benchmark used 100 synthetic repositories and 10,000 files. Cold indexing took 3.42 s. An unchanged refresh took 145 ms and read zero source blobs. A one-file edit took 156 ms and read one blob. The 500 in-process queries recovered the expected endpoints. Those timings exclude gateway overhead.

## Measured results

Four overlapping local workloads on 23 December 2026 exercised 342,400 requests. The operator checked results and reconciled gateway audit counts. There were 333,270 successful calls, 9,130 expected denials and no unexpected failures in these runs. The first workload began during development, before the relay retry change. The other workloads used admission retries. An earlier synchronized burst without retries hit connection refusals and is excluded from these totals.

| Workload | Subjects / client limit | Rounds | Requests | Median round p95 | Worst round p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Dependency expansion every minute for four hours | 550 / 32 | 241 | 132,550 | 51 ms | 107 ms |
| Mixed burst every two minutes for four hours | 550 / 550 | 121 | 66,550 | 1,552 ms | 3,415 ms |
| Grant changes every minute for 165 minutes | 550 / 64 | 166 | 91,300 | 166 ms | 247 ms |
| Mixed, back-to-back for 182 seconds | 1,000 / 96 | 52 | 52,000 | 346 ms | 740 ms |

Times include connecting, server processing, response transfer and client checks, excluding time waiting to start a client thread. Each row summarizes per-round percentiles. The four-hour tests included idle intervals. The back-to-back test averaged about 286 requests per second, with a refresh per round. Its fixture used 100 teams and 10,300 initial files. The worst mixed burst coincided with other workloads. Allow capacity for overlapping work.

<details>
<summary>Engineering appendix · Revocation and audit workload</summary>

With `--rotate-grants`, the harness replaces the issuer policy atomically before each round, moves users between team grants and removes every tenth subject on a rotating basis. The same signed tokens are reused. Revoked subjects must receive an access denial. Permitted users must see evidence from their new team. The harness reconciles both outcomes against the audit log.

</details>

These measurements support a staged pilot. They cover one local OS account and synthetic identities. They do not certify remote latency, organization-wide authorization, production availability or concurrent model inference. Re-run with representative repositories, restrictions and traffic before setting service objectives.

## Repeated synchronized requests

For a representative synchronized run, use the last command in the appendix below. The [recorded gateway results](../benchmarks/distributed_results.json) use 550 synthetic identities, 55 teams, 16 gateway workers and 180 extra Python files per team. Each team also has a handler, a policy file and incident evidence. That gives 10,065 initial files and one version file added during refresh. A writer reindexes on every round. Assignments rotate every five seconds, revoking 55 users per round. Each client checks its visible evidence or expected denial, and the harness reconciles the final audit counts.

| Client limit | Start barrier | Duration | Rounds | Verified requests | Expected denials | Median round p95 | Worst round p95 |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| 48 | First wave | 600 s | 121 | 66,550 | 6,655 | 167 ms | 355 ms |
| 550 | First wave | 30 s | 7 | 3,850 | 385 | 1,579 ms | 1,676 ms |
| 550 | Every round | 180 s | 37 | 20,350 | 2,035 | 1,859 ms | 2,681 ms |

The three local runs verified 90,750 requests, including 9,075 expected denials. Some runs overlapped with one another and with other development work. The first began on the previous index version. These measurements describe one host with small synthetic files and a local socket. Client latency starts after the barrier and excludes time waiting for a client thread. A barrier releases waiting clients together while the gateway processes up to 16 requests at a time. Allow for queueing and additional network latency when planning a pilot.

<details>
<summary>Engineering appendix · Synchronized run commands</summary>

```sh
python -m benchmarks.benchmark_team --users 550 --clients 48 --teams 55 --mixed --extra 180 --rotate-grants --duration 600 --interval 5
python -m benchmarks.benchmark_team --users 550 --clients 550 --teams 55 --mixed --extra 180 --rotate-grants --duration 30 --interval 5
python -m benchmarks.benchmark_team --users 550 --clients 550 --teams 55 --mixed --extra 180 --rotate-grants --synchronize --duration 180 --interval 5
```

</details>
