# DepVoyage at a large e-commerce company

**Historical snapshot · 25 December 2026.** This review covers [v0.10.0 at commit cbf5829](https://github.com/linson007/depvoyage/tree/cbf5829). See the [Enterprise operator guide](ENTERPRISE.md) for the current deployment workflow.

**Decision — use DepVoyage for advisory change review in a bounded pilot. Keep release approval and production incident decisions with service owners.** The most consequential failure is a plausible answer from an incomplete graph. Adding replicas will serve that answer more often without improving its coverage.

The sizing example assumes 300 teams, 5,000 deployable services, 2,000 repositories including several monorepos, 20 million source files, three regions and overlapping releases. These are proposed test dimensions, not measured capacity. PF means a shared platform or product family here. Examples include payments, order management and fulfillment. Each has multiple teams, shared contracts and independent release schedules.

## What the existing design gets right

Keep the [local index](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/engine.py), compiler adapters, [signed repository publication](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py), last good graph, [folder-scoped queries](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/graph.py), citations and explicit traversal limits. Separate local code investigation from company-wide impact analysis. The [shared service](ENTERPRISE.md) already provides a PostgreSQL store and SQLite query replicas. No evidence here justifies replacing both with a graph database.

The architecture supports several distinct questions. Make the distinction explicit in the API, PR report and dashboard.

| Question | Evidence the answer needs |
| --- | --- |
| Who might need to migrate if we remove a field? | Default branch contracts, consumers, candidate library users, owner and compatibility evidence |
| Who is affected by a rollout right now? | Region, active artifact versions, traffic weights, observed edges and observation window |
| What caused yesterday's checkout failures? | Historical deployment and configuration state, trace or event correlation and competing explanations |
| What may this developer see? | Current grants, environment, data classification and destination audience |

## Findings that should block mandatory gates

### 1. A scoped answer can look complete

**Reproduced.** Using the Orders and Cart fixtures in [test_hub.py](https://github.com/linson007/depvoyage/blob/cbf5829/tests/test_hub.py), change the helper in Orders from returning 1 to returning 2. Build the same PR report twice against the synced graph, opening a fresh connection per query and calling `graph.restrict` before `impact_summary`.

| Query access | Returned dependents | Incomplete reasons | Changed or reached parse errors | Unowned services |
| --- | --- | --- | --- | --- |
| Full fixture | Cart, owned by shop/cart | None | 0 | None |
| Orders only | None | None | 0 | None |

Both results satisfy the current [gate's success conditions](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/pr_report.py). This is correct access filtering. The gap is using the caller's visible graph as evidence of company-wide coverage. The [example PR workflow](https://github.com/linson007/depvoyage/blob/cbf5829/examples/ci/pull-request-impact.yml) posts results using a CI identity. A repository audience may also be broader than that identity's intended audience.

**Change.** Keep private queries scoped. Have an authorized policy service evaluate an explicitly registered coverage domain and return a signed decision bound to base SHA, head SHA, policy version, environment and snapshot. Give the PR only an audience-approved summary and a permission-checked link. Never reveal hidden counts, names or paths. A caller without the required policy context always gets advisory status, independent of hidden data. Require separate checks for breaking contracts and consumer test results. Today's gate checks analysis gaps, not compatibility.

**Acceptance.** Repeat the fixture with partial grants, missing consumers, expired attestations and revoked access on each replica. None can issue an organization-wide pass. Adding a hidden service must leave the ordinary restricted response unchanged.

### 2. Successful polling can coexist with missing or outdated facts

**Reproduced.** Publish and sync Cart, then publish a new Cart revision. Make `hub.apply` raise a test-only `ValueError` for the entire next sync. Remove the fault and sync again. Both reports showed Cart rejected, zero applied and the same sequence. [Sync](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) compares the last recorded manifest with the store, then records the observed manifest even for rejected entries. The rejection stays visible. An unchanged digest does not retry automatically. Store errors handled by the separate `STORE_ERRORS` branch have different behavior.

**Also found by inspection.** [Pending events](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) for never-published repositories return `unknown_repository`. The [impact check](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/impact.py) flags stale repositories among the origin and reached services. A pending consumer adding its first dependency can be absent from that set. [Query readiness](https://github.com/linson007/depvoyage/blob/cbf5829/deploy/helm/depvoyage/templates/query.yaml) tests a TCP socket and startup accepts a nonempty graph file after sync failure. [Graph preparation](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) can create an empty database before fetching a manifest. A listening gateway therefore cannot establish readiness for release decisions.

**Change.** Track desired, observed and successfully applied revisions separately. Reconcile against an independent catalog and default-branch heads, including first publications and missed webhooks. Use bounded retries for recoverable failures, quarantine invalid digests with reason and provide operator replay after a fix. Keep the last good graph for explicitly stale browsing. Expose snapshot age, missing publishers, oldest pending change and applied revision lag to operators. Require a valid initialized snapshot, correct format, usable policy and coverage within the agreed time budget for decision traffic. Keep process liveness independent.

**Acceptance.** Inject a missed webhook, a never-onboarded service, bad facts, a repaired resolver, a cold start without PostgreSQL and a restore reusing sequence numbers. Healthy publishers progress, old data is labeled, replay converges to a clean rebuild and no incomplete domain passes.

### 3. Production state is modeled at repository granularity

[Deployment storage](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) selects one revision per environment and repository. If a monorepo deploys Checkout at B, Refunds at A and a 5% Checkout canary at C, no single production revision describes it. Separate environment names can approximate regions but cannot capture concurrent releases within a region. Recent bundles and currently deployed revisions are retained, while [deployment updates](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) overwrite the previous selection. This limits historical incident reconstruction.

**Change.** Introduce stable IDs for organization, PF, domain, team, service, component and repository. Model a deployment as service ID, artifact digest, source revision, build target, environment, region, cluster, rollout ID, traffic share, configuration revision and validity interval. Keep an append-only deployment history and derive current views. Track intended and observed rollout separately. Use immutable catalog IDs across path changes, transfers and renames. Record owner validity and on-call escalation separately from code review ownership.

**Acceptance.** Replay the A/B/C example, a regional rollback and a team transfer. A query at each timestamp must return the right code and responsible team without changing other components in the repository.

## Scaling findings

### 4. Small questions perform work across the catalog

**Measured locally.** Three calls per cell, median milliseconds, Python 3.14.4, in-memory SQLite. One declared service, one path and one unresolved call per service. Each query targets only service zero or its node. No network, concurrent writers, authentication, source text or meaningful downstream fan-out.

| Declared services | Node impact | Service impact |
| ---: | ---: | ---: |
| 250 | 1.5 ms | 3.2 ms |
| 1,000 | 18.7 ms | 37.8 ms |
| 2,500 | 105.1 ms | 210.3 ms |
| 5,000 | 413.7 ms | 830.4 ms |

Five times as many services took about 22 times as long in this fixture. This isolates a scaling problem, not an enterprise latency forecast. [Catalog.entry](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/services.py) scans every declared prefix for a path. [Service lookup](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/impact.py) enumerates distinct edge paths, and [summary](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/impact.py) assigns unresolved calls and errors to roots on each request. [PR pagination](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/pr_report.py) repeats the query for each page. A transaction pins a single graph call, but successive remote pages can hit different revisions or replicas.

**First engineering changes.** Walk path ancestors using the existing dictionary and cache the longest match per folder. Materialize indexed service-to-path mappings, reverse contract edges, owner mappings and diagnostics by authorization boundary. For grants inside a service, count only visible paths. Pin all batches and cursors to the same snapshot and policy generation, recheck authorization on each page and restart on incompatible changes. Keep edge, depth and seed limits explicit. Test high-fan-out SDKs and event topics before changing them.

**Acceptance.** Require parity with nested declarations, restricted grants and a clean rebuild. Set an initial engineering target of under 100 ms for both 5,000-service microbenchmark queries. Separately measure real end-to-end tails.

### 5. Publishing one change multiplies work across replicas

[Store construction](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) opens a connection and runs schema initialization, including a PostgreSQL advisory lock, on each [ingest request](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py). [Writes](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) serialize on one sequence row while updating bundle content and history. This protects ordering. Preserve that guarantee. [Sync](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) fetches a full manifest, replaces changed repositories and runs all seven [resolver families](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/engine.py) for a changed batch. A failed batch can repeat resolution per repository.

With six query replicas and three environment views plus main, the [chart](https://github.com/linson007/depvoyage/blob/cbf5829/deploy/helm/depvoyage/values.yaml) creates 24 graph copies and 24 sync loops. At 15-second polling, that is nominally 96 manifest checks per minute while idle. A main-only change reaches six copies, not all 24. At 2,000 repositories and 20 retained revisions averaging 10 MiB each, history payloads alone would be about 391 GiB before current copies, deployed exceptions, database overhead, WAL or backups. Measure actual size distributions first.

**Sequence of improvements**

1. Move schema creation to migrations. Pool connections, apply bounded admission per publisher and measure lock wait, WAL volume, payload bytes, merge time per resolver and replica lag.
2. Keep immutable bundles by digest, with transactional metadata and an ordered outbox. Acknowledge durable receipt separately from graph availability. Reconcile a periodic full manifest after missed events or restore.
3. Recompute relationships for changed identifiers and both old and new neighbors. Include deletions and ambiguous-to-unique transitions. Compare the derived graph with a full rebuild before switching reads.
4. If replica rebuild cost dominates, build versioned read snapshots once per trust domain and distribute them atomically. Retain a small authorized cross-domain contract directory so partitioning does not hide dependencies. Partition further only after measuring query and rebuild budgets.

### 6. Large repositories need smaller units of work

[Export](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) assembles repository rows in memory. [Limits](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) are 64 MiB for the signed request and 512 MiB decompressed. [Apply](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) replaces the repository. The sample PR workflow indexes both revisions from scratch. Local incremental indexing does not eliminate these CI and hub costs.

Use build targets as publication units. Cache facts by content, compiler, build flags, dependency graph, schema and extractor version. Reuse the indexed merge base and invalidate reverse dependencies on public API or config changes. Publish bounded chunks with checksums and one signed manifest per revision. Activate only complete generations and preserve deleted paths as tombstones until consumers reconcile. Report skipped files, unsupported languages, generated sources and compiler coverage by component. Test a one-line change, shared build-file change, module move, partial upload and full clean rebuild on the largest real repository.

## E-commerce correctness and operations backlog

| Priority | Current boundary and business risk | Deliverable and verification |
| --- | --- | --- |
| P0 | [Service declarations](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/services.py) and [webhook aliases](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) depend on names and paths. Two organizations can have an orders repository. | Platform catalog maps immutable SCM IDs to allowed publishers and component roots. Reject collisions during onboarding. Require an accountable team, PF, criticality, lifecycle and fallback contact for every critical service. |
| P0 | [HTTP environments](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/http_gateway.py) share grant rules. The [operator dashboard](ENTERPRISE.md#inspect-a-query-host) opens a complete file. | Separate trust domains or enforce environment and data-class grants. Keep source sharing off by default. Test report audiences, backup access, revocation, deletion and audit delivery. Keep the full-file dashboard private. |
| P1 | [Package usage](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/impact.py) reports requested ranges. [Symbol matching](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/java_context.py) deliberately drops versions. A potential SDK user can be mistaken for an affected deployment. | Import resolved dependency trees, lockfiles and artifact SBOMs. Distinguish declared, resolved, packaged and running versions. Test two payment SDK majors and a transitive dependency. |
| P1 | [Topics and tables](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/services.py) depend on optional namespaces. Dynamic routing and unrecognized stacks leave gaps. | Require broker cluster, tenant, schema subject/version and database namespace where applicable. Add consumer groups, retries, dead letters, CDC and batch jobs based on inventory. Test identical topic names in unrelated clusters and schema evolution. |
| P1 | [Trace importer](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/import_traces.py) retains latest HTTP client observations. A rare refund or seasonal route can disappear from sampled traffic. | Add sanitized route templates, messaging and RPC observations, region, time window, sampling coverage and provenance. Preserve static-only, observed-only and conflicting evidence. Never use absence of traffic as proof of disuse. |
| P1 | [Format checks](https://github.com/linson007/depvoyage/blob/cbf5829/depvoyage/hub.py) require matching index formats. Sample workflows install from a moving Git reference. | Pin reviewed builds, distribute reusable CI templates and automate key rotation. Stage a dual-reader or parallel-store migration with replay and rollback. Verify old and new publishers during rollout. |
| P1 | [CI](https://github.com/linson007/depvoyage/blob/cbf5829/.github/workflows/test.yml) exercises synthetic users, while the hub tests default to SQLite. The [chart guide](ENTERPRISE.md#what-is-not-covered) records no cluster run. | Add isolated PostgreSQL integration CI and staging with real ingress and test identity provider, disruption budgets, zone spread, resource and disk alerts, audit retention, load shedding, failover and timed restore. |

## Pilot and expansion plan

**Weeks 1–3, platform and service owners.** Select 30–50 connected services across checkout, pricing, inventory, payments, fulfillment and returns. Include one monorepo, a shared SDK, an asynchronous consumer and a restricted domain. Freeze independent labels before running queries. For example, remove a field from OrderPlaced and verify direct consumers, delayed refund handlers and unrelated clusters. Record incorrect links, missing links, abstentions and wrong owners separately. Establish the denominator from the deployment catalog, not the graph.

**Weeks 4–8, graph and CI teams.** Deliver coverage-aware decisions, replay, service identity, prefix lookup and pinned queries. Run advisory reports on at least 100 historical changes plus live PRs. Compare owner routing and review time with current practice. Break results down by language, protocol, PF, criticality and direct versus transitive impact. Hold out entire teams for evaluation. Treat a missed critical consumer as a reason to investigate before expansion.

**Weeks 9–12, reliability and identity teams.** Expand to 300–500 services only after the first checks pass. Replay 5,000 synthetic services with realistic file and fan-out distributions, 32/100/250 simultaneous clients and concurrent publication bursts. Include grant rotation, replica loss, stale credentials, database failover, a hot SDK, cold caches and a four-hour soak. Capture tail latency, queue time, CPU, memory, WAL, disk, retries, lag and cost per 1,000 reports. Repeat on representative private repositories before approving broader use.

**Proposed exit criteria, subject to owner agreement**

- All critical components have verified owners and deployment identity. Every decision includes snapshot, scope, freshness and evidence provenance. Zero unauthorized disclosures in the test matrix.
- At least 95% direct-consumer recall and 90% precision on held-out changes, with sample counts and confidence intervals by category. No known missed critical consumer in the release set. Insufficient samples stay advisory.
- At agreed peak load, p95 interactive impact under 2 seconds, p99 under 5 seconds and p95 PR analysis under 2 minutes. Measure CI checkout and indexing separately as well as end to end.
- 99% of accepted publications queryable within 5 minutes. Report push-to-publication lag separately. Demonstrate recovery within 30 minutes with at most 5 minutes of lost accepted publications. Verify replay, policy restoration and audit reconciliation.

## Validation scope and reproduction

Local Python 3.13 with the repository's CI Python requirements ran 511 discovered tests, 391 passed and 120 skipped. Skips included Go, optional compilers, grammars and semantic models. The two fixture checks used a temporary SQLite hub. PostgreSQL contention, Kubernetes, production identity, enterprise repositories and real incident accuracy were not measured. See [readiness](READINESS.md) and [accuracy](ACCURACY.md) for the project's evaluation boundaries.

Run the catalog experiment from the repository root. It inserts synthetic facts directly to isolate query work.

```python
from depvoyage import engine, impact
import sqlite3, tempfile, pathlib, time, json, statistics

with tempfile.TemporaryDirectory() as root:
    db = sqlite3.connect(":memory:")
    engine.index(db, pathlib.Path(root), False)
    for n in [250, 1000, 2500, 5000]:
        db.execute("DELETE FROM bindings")
        db.execute("DELETE FROM edges")
        for i in range(n):
            s = f"s{i}"
            db.execute(
                "INSERT INTO bindings VALUES(?,?,'svc_declared',?,1)",
                (s + "/depvoyage.services.json", json.dumps(dict(name=s, path=s + "/")), s),
            )
            db.execute(
                "INSERT INTO edges VALUES(?,?,'calls','unresolved:foo',1)",
                (s + "/api.py", "python:" + s + "/api.py.call"),
            )
        db.commit()
        for q in [dict(node="python:s0/api.py.call"), dict(service="s0")]:
            times = []
            for _ in range(3):
                t = time.perf_counter()
                r = impact.impact_summary(db, **q)
                times.append(round(1000 * (time.perf_counter() - t), 1))
            print(n, q, r["status"], r["unresolved_calls"], times, flush=True)
```
