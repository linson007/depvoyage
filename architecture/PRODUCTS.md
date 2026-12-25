# Teams vs Enterprise

**Both deployments are free and open source.** Choose where to run DepVoyage based on who needs to review a change. You can use both together.

- **DepVoyage Teams**

  Review a pull request on your laptop. Trace callers, check source lines and choose tests for a Markdown draft.

  [Set up Teams](#review-a-change-with-teams) [Try the demo](https://linson007.github.io/depvoyage/dashboard.html?view=review)

- **DepVoyage Enterprise**

  Run a shared graph on your infrastructure. Compare commits, collect owner evidence and check release readiness in CI.

  [Set up Enterprise](#coordinate-a-release-with-enterprise) [Try the dashboard](https://linson007.github.io/depvoyage/enterprise-dashboard.html)

## Follow one Commerce release

Use the demo switcher to see how the same change looks to three people. All data is synthetic. No login, uploads or live services are required.

1. **Developer** — In the [Teams dashboard](https://linson007.github.io/depvoyage/dashboard.html?view=review), build a review for `orders/api.py`. Follow the cancellation event to Shipping and Warehouse.
2. **Release operator** — In the [Enterprise dashboard](https://linson007.github.io/depvoyage/enterprise-dashboard.html), check why the staging release is on hold. Open **Publication details** to see which Warehouse revision is pending. In **Enterprise review**, choose **Check coverage** and filter to repositories needing attention.
3. **Service owner** — In the [review portal](https://linson007.github.io/depvoyage/review-portal.html), filter the registry by `blocked`. Expand **Migration history** to read the Warehouse decision. In **Incident timeline**, enter 21 September 2026 at 14:13 UTC to see the artifacts observed during the sample incident.

The sample only replays recorded results. [Real portal access](ENTERPRISE.md#start-the-shared-portal) requires authentication and repository grants. Only authorized reviewers can record decisions.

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

Open **Team review** to inspect callers in Cart and Support. Select citations and tests, then download the edited draft. Run those tests separately. Check for missing repositories and remove private details before sharing. After edits, run `depvoyage refresh --workspace shop`.

These commands leave agent settings alone. [Connect an assistant](../README.md#connect-a-coding-agent) or [share a portable team.json](SMALL_TEAM.md#share-a-portable-workspace) so colleagues can index their own checkouts.

## Coordinate a release with Enterprise

If Cart and Support deploy independently, check which commits their owners verified. A platform operator sets up the hub once. Developers can keep using Teams.

1. Install the hub extra in a dedicated Python 3.13 environment. From a private directory, run `python3 -m pip install "depvoyage[hub]==0.10.4"`.
2. [Configure repository signing](ENTERPRISE.md#publish-from-each-repository) and [start the shared service](ENTERPRISE.md#run-the-shared-service). Publish each repository from trusted CI and synchronize the query host.
3. Prepare [expected.json](ENTERPRISE.md#check-expected-revisions) from independent release records. On the trusted host with the synchronized graph, run the checks below.

```sh
depvoyage --db graph.sqlite enterprise-review --expect expected.json orders/api.py
depvoyage web --graph graph.sqlite
```

Open **Enterprise review** and check missing or stale commits. A local workspace alone shows **Team review**. Keep the operator dashboard private. Its notes stay local.

For shared decisions, [register a release](ENTERPRISE.md#register-a-release) and [enable the authenticated portal](ENTERPRISE.md#start-the-shared-portal). Use one authoritative review database per active release. Repository access and review permission are separate.

## When should we use both?

Keep Teams for day-to-day work. Add Enterprise when another service owner must verify compatibility before you ship. Developers can [compare local commits with permitted release revisions](ENTERPRISE.md#compare-a-local-change-with-the-shared-graph) without giving their workspace to the operator.

Both review commands can succeed while reporting gaps. To hold a release, [run the separate gate in protected CI](ENTERPRISE.md#enforce-the-release-policy). Require independent tests and owner approval. A passing check cannot detect a service omitted from both the graph and the plan.

## Upgrade an existing installation

Use [DepVoyage v0.10.4 or later](../README.md#upgrade-depvoyage). Preserve installed extras, refresh the workspace and restart running processes. Existing indexes need no format migration. The portal stays disabled until configured. [Back up the review database](ENTERPRISE.md#back-up-and-upgrade) before upgrades.
