# DepVoyage Team or Enterprise?

Choose by who needs to make the decision. Both workflows ship in the same DepVoyage package. A developer can use Team for daily changes even when a release owner runs Enterprise.

| Question | Team | Enterprise |
| --- | --- | --- |
| Who reviews the change? | A developer and their teammates | Service owners and a release operator |
| What does the graph cover? | Selected local checkouts | Repositories published to a shared query host |
| What can I share? | A portable workspace configuration and an edited Markdown draft | A versioned release plan, scoped revision history and migration evidence |
| Who can see it? | Anyone with access to the private index can read its contents | The optional portal checks whole-repository grants. Only registered reviewers with review scope can record decisions. |
| Can it block a release? | Reviews are advisory | A protected CI job can require the operator gate to pass |

## Review a change with Team

Suppose Orders changes how it calculates prices. Start with the [three-checkout setup](SMALL_TEAM.md#add-the-other-repositories). From the shop workspace, refresh the index and follow the callers into Cart and Support.

```sh
depvoyage refresh --workspace shop
depvoyage team-review --workspace shop orders/src/pricing.py
depvoyage web --workspace shop
```

Open **Team review** to inspect source citations and choose tests for the draft. Run those tests yourself. Check for missing repositories and remove private details before sharing the Markdown. Teammates can [recreate the workspace](SMALL_TEAM.md#share-a-portable-workspace) with their own checkouts.

## Coordinate a release with Enterprise

When Cart and Support deploy separately, a caller list alone cannot tell you which revision each owner reviewed.

1. [Publish repository facts](ENTERPRISE.md#publish-from-each-repository) and compare the indexed commits with the release owner's expected revisions.
2. [Register the release](ENTERPRISE.md#register-a-release) on one trusted query host. Give each repository an owner and authorized reviewers.
3. [Enable the authenticated portal](ENTERPRISE.md#start-the-shared-portal) for the pilot. Collect migration evidence from each owner. Developers can [compare permitted revisions locally](ENTERPRISE.md#compare-a-local-change-with-the-shared-graph).
4. [Run the gate in protected CI](ENTERPRISE.md#enforce-the-release-policy) with trusted base and head commits. Require independent tests and owner approval. A passing check cannot detect a service omitted from both the graph and the plan.

## Upgrade an existing installation

Use [DepVoyage v0.10.4 or later](../README.md#upgrade-depvoyage). Preserve any installed extras, refresh the workspace and restart running processes. Existing indexes need no format migration. Team needs no additional dependency.

For the self-hosted pilot, install the HTTP extra on the gateway and configure [identity and access](IDENTITY.md). The portal stays disabled until the operator supplies a separate review database. Keep one authoritative copy per release and [back it up](ENTERPRISE.md#back-up-and-upgrade). Keep the private dashboard bound to loopback. Its local notes do not sync to the portal.
