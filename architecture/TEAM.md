# Evaluating a shared index for 500 or more developers

A team of 550 developers can have a few active requests or hundreds arriving together. Test both. The current design serves local OS accounts through a Unix socket on one Linux or macOS host. It has a single SQLite writer. Remote developers need an existing managed workspace or a relay on that host. There is no built-in remote transport, failover or distributed writer.

## Preparing a pilot

1. Pick one trust boundary and one environment per index. Use a dedicated service account, local storage and a private database directory. Follow the [gateway](../GATEWAY.md) and [identity](IDENTITY.md) setup. Each request receives the intersection of its OS and token grants. When federating users behind one UID, retain the identity provider's logs for subject attribution. Gateway logs contain the UID and omit the subject.
2. Rebuild a separate index before switching clients to a new schema. Use `sync.py --wal` for concurrent reads and refreshes. WAL is persistent and creates sidecar files. Keep them under the same access controls as the database. Use SQLite's online backup API for live backups. Rehearse restoring a snapshot and replaying Git refreshes with fresh policies.
3. Start with the default 16 active handlers. The requested socket backlog is 1,024 and the OS may cap it. A relay retries connection admission with jitter for up to 30 seconds before sending its message. It never resends after writing. A SQLite progress callback interrupts long queries after approximately 20 seconds of processing. It cannot impose a wall-clock deadline on Python code or blocked I/O.
4. Monitor audit outcomes, `duration_ms`, client-side queueing, refresh age, parse errors, memory, disk use and WAL growth. Audit timing starts at authorization and excludes the connection queue. Check token expiry, policy revocation, missing grants, stale exports and interrupted refreshes with test accounts.
5. Roll out by team. Compare burst and sustained latency with your service objectives. Require zero out-of-scope results and reconcile every tool response with the audit. Pause rollout on access errors or unexplained evidence gaps. If one host cannot meet the agreed latency at peak traffic, partition by trust boundary and capacity. Each partition has independent evidence coverage.

## Reproduce locally

The harness uses the actual Unix gateway, one OS UID, distinct signed JWT subjects, 55 team grants, a disposable key and a local WAL database. It checks returned evidence paths and audit totals. Credentials and test data stay in a temporary directory. The full burst needs sufficient thread and descriptor limits. CI uses 16 client threads for portability.

```sh
.venv/bin/python -m pip install -r requirements-identity.txt
.venv/bin/python benchmark_team.py --users 550 --clients 32
.venv/bin/python benchmark_team.py --users 550 --clients 550 --mixed --extra 100
.venv/bin/python benchmark_team.py --users 550 --clients 550 --mixed --extra 100 --duration 14400 --interval 120
.venv/bin/python benchmark.py --pairs 5000 --repos 100 --queries 500
```

Each round submits one request per identity while a writer refreshes the index. The first round synchronizes the first group of client threads at a barrier. Subsequent rounds use the thread pool without a start barrier. `--clients` is an upper bound. Mixed requests rotate by identity through dependency expansion, Python control flow, change investigation and incident triage. The expanded fixture starts with 5,665 files across 55 folders, including 5,500 unrelated Python files. Each user sees one team. Real organizations may have wider grants, larger graphs, slower filesystems and more expensive queries.

The separate Git benchmark used 100 synthetic repositories and 10,000 files. Cold indexing took 3.42 s. An unchanged refresh took 145 ms and read zero source blobs. A one-file edit took 156 ms and read one blob. The 500 in-process queries recovered the expected endpoints. Those timings exclude gateway overhead.

## Acceptance evidence

A synchronized local test with 550 mixed clients completed all 550 requests with verification of team scope and audit count. The measured p95 was 1.71 seconds. This is a single-host simulation. The test cannot certify remote latency, organization-wide authorization, production availability or concurrent model inference.
