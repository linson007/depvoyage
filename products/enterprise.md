# DepVoyage Enterprise

**Which teams need to act before we remove an API field, and how much of the organization did we check?**

Enterprise is the shared review workflow for organizations where several teams own the evidence needed to review a change. Platform engineers operate the shared graph, service owners verify dependencies, and engineering leaders use the findings to plan migrations.

**Current status.** DepVoyage is a developer preview suitable for controlled, advisory pilots. The optional operator policy gate can block a CI step. Service owners retain final approval. Managed hosting and a production SLA remain commercial proposals.

## A change across teams

Orders plans to remove a price field. A developer uses [DepVoyage Team](teams.md) to inspect the local diff. Cart appears in the shared graph, Support has an outdated publication, and another business unit has separate access rules.

| Participant | Decision to make | Evidence needed |
| --- | --- | --- |
| Orders developer | Can we retire the field in this release? | Changed contract, known callers and evidence of actual field use |
| Cart owner | Do we need to migrate? | Cited consumer code and a compatibility test |
| Platform engineer | Is the review sufficiently complete? | Expected repositories, published revisions, freshness, analysis failures and review permissions |
| Release owner | Proceed, defer or stage the migration? | Verified consumer readiness and an explicit account of unresolved risks |

In this example, keep the field available while Support refreshes its publication and the authorized reviewers check coverage. A developer who cannot see a consumer must not receive its name, path or even a hidden-consumer count.

## What can run today

| Component | Current capability | Operational boundary |
| --- | --- | --- |
| [Shared service graph](../architecture/ENTERPRISE.md) | Repository builds publish signed facts to a PostgreSQL hub. Query hosts synchronize local SQLite copies. | A last good publication can be stale. Check the revision for each relevant repository. |
| [Identity and access](../architecture/IDENTITY.md) | The MCP gateway applies folder grants and supports signed identities and groups. | A scoped query answers only for the caller's visible evidence. |
| [Change review](../architecture/ENTERPRISE_REVIEW.md) | Impact summaries and PR reports identify candidate consumers, owners and analysis gaps. | A passing analysis check cannot establish contract compatibility or organization-wide coverage. |
| [Operations](../architecture/OPERATIONS.md) | Operators can use replicas, metrics, audit export and deployment tooling. | Validate recovery, revocation and capacity in the intended environment. |

The [private dashboard](../README.md#open-the-local-dashboard) can open a synchronized graph read-only. It exposes the whole graph to its operator. Never share that link as a multi-user portal. Use the [gateway](../GATEWAY.md) for scoped agent access and its separate review portal for human reviewers.

## Operator review in this checkout

Run `depvoyage --db graph.sqlite enterprise-review --expect expected.json orders/api.py` with a [revision manifest](../architecture/ENTERPRISE.md#check-expected-revisions). This private advisory report compares expected repositories and commits with the synchronized snapshot. It also checks sync age and lists impact evidence. It requires full operator access and cannot authorize a release.

Open **Enterprise review** on the [private query host](../architecture/ENTERPRISE.md#track-consumer-migrations) to filter repository exceptions and record migration status and test evidence. Operators can download notes and restore them locally for a matching review. With `--review-state reviews.sqlite`, the private dashboard also displays the active policy decision and outstanding verifications.

## Coordinate a shared release

1. **Administration.** A trusted operator [registers a release](../architecture/ENTERPRISE.md#register-a-release) with repository pins, owners, domains, reviewer IDs, environment, version and changed paths.
2. **Review.** Open the [shared portal](../architecture/ENTERPRISE.md#start-the-shared-portal) through the configured gateway. Each request checks signed identity, repository scope and permitted tools. Ordinary reviewers receive scoped evidence only.
3. **Migration history.** Authorized reviewers record status and compatibility evidence against the current publication. Teams can download their visible baseline for local comparison. The shared history is separate from private notes.
4. **Release policy.** A trusted CI runner [checks the version, base and head](../architecture/ENTERPRISE.md#enforce-the-release-policy). Missing verification, changed bundles or incomplete coverage hold the release. Independently check test results and contract compatibility.
5. **Incident review.** Cross-check [artifact observations](../architecture/ENTERPRISE.md#investigate-a-release-window) against real telemetry for the selected environment and interval.

One portal instance owns the review state for one active release. Validate the deployment and backup workflow before expanding to more teams.

Keep the parsers, graph semantics, citations and MCP contracts shared with Team. A developer should be able to investigate an uncommitted change locally without publishing their working tree.

## Pilot and expansion criteria

Start with [20–50 connected services](../architecture/ENTERPRISE.md#start-with-a-pilot) and active owners in one business domain. This is a suggested pilot scope, not a capacity estimate.

1. Ask owners to list known consumers and non-consumers before showing results. Replay representative changes and record missed links, false matches and time to identify the right reviewers.
2. Repeat a review with different permissions. Verify revocation across replicas and check that reports reveal only evidence approved for their audience.
3. Simulate a failed publication, stale replica and backup restore. Measure snapshot age, recovery time, error rate and tail latency under expected concurrency.
4. Agree on acceptance thresholds with service owners before the pilot. Expand only after reviewing results against the [readiness checklist](../architecture/READINESS.md). Keep release authority with service owners.

## Commercial hypothesis

Test an annual self-hosted subscription with platform leaders for centralized administration, governance, deployment assistance and support. Explore a starting range of USD 15,000–50,000 per year, with active contributors as a sizing measure. Validate the range against pilot outcomes and support costs before quoting customers. Evaluate managed hosting separately with customers whose data policies allow it.

Existing [MIT-licensed capabilities](../LICENSE) remain available. The proposed commercial value comes from operating the graph across teams and coordinating decisions at organizational scale.
