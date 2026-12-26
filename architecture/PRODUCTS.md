# Teams vs Enterprise

**Both deployments are free and open source.** Choose where to run DepVoyage based on who needs to review a change. You can use both together.

- **DepVoyage Teams**

  Review a pull request on your laptop. Trace callers, check source lines and choose tests for a Markdown draft.

  [Set up Teams](#review-a-change-with-teams) [Try the demo](https://linson007.github.io/depvoyage/dashboard.html?view=review)

- **DepVoyage Enterprise**

  Check how much of the declared release scope has been reviewed. Run a shared graph on your infrastructure to compare published commits, collect owner evidence and check a release plan in CI.

  [Set up Enterprise](#coordinate-a-release-with-enterprise) [Try the dashboard](https://linson007.github.io/depvoyage/enterprise-dashboard.html)

## Follow one Commerce release

Use the demo switcher to see how the same change looks to three people. All data is synthetic. No login, uploads or live services are required.

1. **Developer** — In the [Teams dashboard](https://linson007.github.io/depvoyage/dashboard.html?view=review), choose **Build review draft** for `orders/api.py`. Follow the cancellation event to Shipping and Warehouse under **Who to involve**, then use **Preview draft** to see the Markdown.
2. **Release operator** — In the [Enterprise dashboard](https://linson007.github.io/depvoyage/enterprise-dashboard.html), check why the staging release is on hold. Open **Publication details** to see which Warehouse revision is pending. In **Enterprise review**, choose **Check coverage** and filter to repositories needing attention.
3. **Service owner** — In the [review portal](https://linson007.github.io/depvoyage/review-portal.html), filter the registry by `blocked`. Expand **Migration history** to read the Warehouse decision. In **Incident timeline**, enter 21 September 2026 at 14:13 UTC to see the artifacts observed during the sample incident.

The read-only sample replays synthetic results. Recording decisions is available to authorized reviewers in a [configured Enterprise portal](ENTERPRISE.md#start-the-shared-portal). In that portal, use the timeline to display and filter operator-supplied artifact windows from the release plan. Verify them separately against live telemetry.

## One open-source project

Both deployments use the same [MIT-licensed package](../LICENSE). Every feature, including access controls and release governance, is available without a subscription or license key. The license places no limits on users or repositories. Capacity depends on your infrastructure and workload.

You run the services and cover their operating costs. The shared Enterprise portal is a self-hosted pilot. DepVoyage does not provide managed hosting or a production support SLA.

## Compare features

| Capability | Teams | Enterprise |
| --- | --- | --- |
| Primary users | Developers and reviewers | Platform engineers and service owners |
| Repository coverage | Selected local Git checkouts | Signed publications from participating repositories |
| Storage | Private SQLite index | Central hub, typically PostgreSQL, with synchronized SQLite query hosts |
| Agent access | Local MCP reads the selected index | Gateway grants limit each caller’s access |
| Change review | Caller citations, owners, suggested tests and Markdown export | Adds expected commits, publication gaps and sync age |
| Collaboration | Share a checkout list and an edited draft | Register reviewers and track migration evidence by release |
| Release decision | Advisory report | Optional policy gate in protected CI |

Both workflows depend on the quality of the indexed evidence. The shared graph omits source text by default. [Enable source sharing](ENTERPRISE.md#share-searchable-source) only for approved repositories.

## Review a change with Teams

Suppose Orders changes how it calculates prices. On macOS or Linux with uv installed, put the Orders, Cart and Support Git checkouts under `~/shop`. Substitute your own checkout names and indexed path.

```sh
uv tool install depvoyage
depvoyage init ~/shop --yes --only orders --only cart --only support --client none
depvoyage doctor ~/shop
depvoyage team-review --workspace shop orders/src/pricing.py
depvoyage web --workspace shop
```

Open **Team review** and build a draft from your changed files. Use the owner and test sections to inspect callers in Cart and Support and decide what to verify. Select citations and tests, then download the edited draft. Run those tests separately. Check for missing repositories and remove private details before sharing. After edits, run `depvoyage refresh --workspace shop`.

These commands leave agent settings alone. [Connect an assistant](../README.md#connect-a-coding-agent) or [share a portable team.json](SMALL_TEAM.md#share-a-portable-workspace) so colleagues can index their own checkouts.

Indexed drafts show the snapshot generation when available. In the private dashboard you can include indexed branches, commits and file digests in Markdown and [compare up to five saved drafts](SMALL_TEAM.md#compare-saved-reviews) two at a time. A checkout commit can differ from the indexed working files. A [scoped Enterprise baseline](ENTERPRISE.md#compare-a-local-change-with-the-shared-graph) compares the last indexed local commits with release pins.

Teammates exchange Markdown manually. Draft history stays in the browser. The separate [PR reporting command](ENTERPRISE.md#report-on-pull-requests) can publish a detailed GitHub comment or count-only results in trusted CI. A team configuration uses exact checkout names and has no schema version or checkout aliases.

### Evaluate Teams

Time how long it takes reviewers to verify the first caller with their usual workflow and with Teams. Replay known changes, including one with an omitted checkout. Agree on pilot thresholds for missed callers, incorrect suggestions and review time before the trial. Check whether a teammate can repeat the review after independently confirming the checkout selection and revisions.

## Coordinate a release with Enterprise

If Cart and Support deploy independently, check which commits their owners verified. A platform operator sets up the hub once. Developers can keep using Teams.

1. [Install the hub extra](ENTERPRISE.md#publish-from-each-repository) in a dedicated Python 3.12 environment, as used by the deployment image and CI examples.
2. [Configure repository signing](ENTERPRISE.md#publish-from-each-repository) and [start the shared service](ENTERPRISE.md#run-the-shared-service). Publish each repository from trusted CI and synchronize the query host.
3. Prepare [expected.json](ENTERPRISE.md#check-expected-revisions) from independent release records. On the trusted host with the synchronized graph, run the checks below.

```sh
depvoyage --db graph.sqlite enterprise-review --expect expected.json orders/api.py
depvoyage web --graph graph.sqlite
```

Open **Enterprise review** and check missing or stale commits. A local workspace alone shows **Team review**. Keep the operator dashboard private. Its notes stay local.

**Organization** shows the current query host's graph. Its policy panel requires both a synchronized hub graph and `--review-state reviews.sqlite` with the registered release state. Check each deployment environment on its corresponding query host.

For shared decisions, [register a release](ENTERPRISE.md#register-a-release) and [enable the authenticated portal](ENTERPRISE.md#start-the-shared-portal). Repository access and review permission are separate.

### Enterprise pilot limits

- **Release and deployment scope.** One active release per portal and SQLite state file. The hub tracks one deployed revision per repository and environment, including monorepos. Service-level approvals, regions, clusters, canaries and append-only deployment history are outside the pilot.
- **Administration and access.** Operators register JSON plans and reviewer IDs through the CLI. The gate evaluates the newest decision for each repository and holds if that decision fails verification, evidence, reviewer or bundle checks. The portal accepts a pasted bearer token from one issuer and audience. Writes require repository access, reviewer registration and the `depvoyage:review` scope. Follow the [portal setup guide](ENTERPRISE.md#start-the-shared-portal) for access limits.
- **Release gate.** Protected CI reads local graph and state files on a trusted query host. It checks declared paths and repositories and flags extra repositories in the graph. The result is unsigned and local. Independently verify the plan covers the full diff and all affected services.
- **Operations.** Helm deploys the ingest hub and query hosts. In the documented deployment, the hub writes to PostgreSQL and each query host maintains its own synchronized SQLite graph. Configure the portal separately and manage review-state backups, audit retention and source retention with the [operator guide](ENTERPRISE.md#operate-it). A highly available portal is outside the pilot.

## When should we use both?

Keep Teams for day-to-day work. Add Enterprise when another service owner must verify compatibility before you ship. Developers can [compare local commits with permitted release revisions](ENTERPRISE.md#compare-a-local-change-with-the-shared-graph) without giving their workspace to the operator.

Both review commands can succeed while reporting gaps. To hold a release, [run the separate gate in protected CI](ENTERPRISE.md#enforce-the-release-policy). Require independent tests and owner approval.

## Upgrade an existing installation

[Upgrade to the latest release](../README.md#upgrade-depvoyage). Team reviews and shared release governance require v0.10.4 or later. The Enterprise **Organization** view requires v0.10.5 or later. See [release compatibility](../CHANGELOG.md#release-compatibility) for details. Preserve installed extras, refresh the workspace and restart running processes. Existing indexes at the current format need no migration. The portal stays disabled until configured. [Back up the review database](ENTERPRISE.md#back-up-and-upgrade) before upgrades.
