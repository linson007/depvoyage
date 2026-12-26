# One service graph for many teams

**DepVoyage Enterprise** is free, self-hosted and [MIT-licensed](../LICENSE). Platform operators run the shared graph and service owners review releases. [Compare deployments](PRODUCTS.md), review the [Enterprise pilot limits](PRODUCTS.md#enterprise-pilot-limits) or [start with local Team reviews](SMALL_TEAM.md). For a first deployment, [configure publishers](#publish-from-each-repository), [run the hub](#run-the-shared-service) and [check revisions](#check-expected-revisions) before enabling the optional [review portal](#start-the-shared-portal).

Each repository publishes its own dependency facts after a merge. A central store keeps the latest good copy of each one. Query hosts combine them into a graph that agents, people and pull requests can ask who is affected by a change.

```mermaid
flowchart LR
    A["Repository build"] -->|signed facts| B["Ingest service"]
    G["Git push webhook"] -->|new commit| B
    B --> C[("PostgreSQL")]
    C --> D["Query host 1"]
    C --> E["Query host 2"]
    D --> F["Agents and pull requests"]
    E --> F
```

Query hosts answer from a local copy, so they keep working while the store is down. If one repository sends unusable facts, the others still update.

## Start with a pilot

1. Choose 20 to 50 connected services with active owners.
2. Ask those teams to list their real dependencies before they see any results.
3. Compare the lists with `impact_summary`. Record missed and wrong links.
4. Declare names the analysis could not work out, then measure again.

The bundled tests check specific code patterns. They do not tell you how accurate the graph is on your code.

## Name your services

Service names come from Spring application names, checkout folders and Kubernetes services. Add `depvoyage.services.json` where those are missing or ambiguous. A declaration takes precedence.

```json
{
  "services": [
    {
      "name": "orders",
      "path": "services/orders",
      "hosts": ["orders.internal"],
      "gateway": [{"host": "api.shop.example", "prefix": "/orders", "strip": true}],
      "owner": "team:commerce/orders",
      "kafka_cluster": "commerce",
      "database": "orders-primary",
      "environment": "prod"
    }
  ]
}
```

Only `name` and `path` are required. Paths are relative to the file. A repository can declare services only inside its own folder.

- **Topics** join by name across all services until you set `kafka_cluster`. Set it wherever two clusters reuse a topic name. Match it in [Kafka observation imports](CONTEXT.md#reconcile-kafka-traffic). Use the observed and declared topic roles in the dashboard to check the evidence.
- **Tables** stay separate for each service until you set `database`. Services with the same value share tables. Match it to one known `db.namespace` for [SQL observation imports](CONTEXT.md#reconcile-database-access).
- **Owners** come from this file, then CODEOWNERS and Backstage `catalog-info.yaml`.
- **Environment** is an optional service label shown by `list_services`. Use deployment records to select revisions for an environment graph.

## Publish from each repository

Create one key per repository and give the public half to the hub administrator.

Use Python 3.12 for the hub extra, matching the container image and CI examples. Run these commands from a private directory outside the source checkout.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install --upgrade "depvoyage[hub]"
depvoyage-hub keygen orders.pem
```

The hub policy lists which repositories each key may publish. The optional webhook settings mark a repository as out of date until its next build arrives.

```json
{
  "keys": {"orders": {"public_key": "PUBLIC_KEY_FROM_KEYGEN", "repositories": ["orders"], "environments": ["prod"]}},
  "github": {"secret_file": "/settings/github-secret", "organizations": ["shop"]}
}
```

Copy the [publishing workflow](../examples/ci/publish-facts.yml) into each repository. Check out the code into a subfolder with the repository's name, because that folder becomes the first part of every path. Use unique repository names. Send webhooks to `/v1/webhooks/github` or `/v1/webhooks/gitlab`.

To publish a signed bundle outside CI, run `depvoyage-hub push orders.bundle --url https://hub.example/v1/bundles` with the file produced by `depvoyage-hub export`. Substitute your ingest endpoint and check the returned `status` before assuming the publication is current.

Bundles omit source chunks by default and retain `.depvoyage.jsonl` evidence lines, including observed service and topic metadata. Keep sensitive values out of manifests. Pass `--excerpts` to include the other cited lines, or see [source search](#share-searchable-source). The hub compares commit timestamps. When timestamps tie, only the same revision or a direct child of the stored revision can update the graph automatically. Review other tied revisions before overriding the selection. To accept a rollback, run `depvoyage-hub ingest --replace`.

No build system access? Run `python3 -m depvoyage.checkouts repos.json /srv/checkouts` to keep a set of approved clones up to date, then index that folder.

### Link shared libraries

A change to library source reaches every service that depends on its package. For exact uses, import a [SCIP manifest](CONTEXT.md#refresh-compiler-exports-with-git) before `export`. Global symbols join by exact identity. Treat version-independent Maven matches as candidates. With source publication and the Java grammar, the query host rebuilds unambiguous Java invocation edges. Verify access separately for each checkout.

Upgrade query hosts and publishers together before publishing the new Java, Kafka and database facts. Reindex each checkout and renew its exports. A shared configuration file can mount only controllers from its own signed repository. For a configuration repository maintained separately, verify service routing independently.

### Share searchable source

Source stays in each repository by default. Sharing it lets agents search code and configuration across teams, and puts a copy in the central store. Get your security team's agreement first.

1. Index with `--code` and export with `--source` in each repository that takes part.
2. Set `query.source` in the chart, or pass `--source` to `depvoyage-hub sync`.

Both sides must opt in. Folder grants apply to source as they do to facts. Recognizable credentials in configuration files are hidden, but this is best effort and program code is copied as is. See the [security policy](../SECURITY.md).

### Record deployments

The main graph follows the latest published commit. Add an environment graph to ask about the commits that are running.

1. List the allowed `environments` beside the key in the hub policy.
2. After each deployment, run the [deployment workflow](../examples/ci/record-deployment.yml) or `depvoyage-hub deploy`.
3. Add the name to `query.environments` in the chart. Its graph is served at `/mcp/prod`.

The hub keeps the 20 newest commits of each repository and every deployed one. It stores one deployed revision per repository and environment. A deployment of an unpublished commit stays pending until its bundle arrives. A repository with no recorded deployment is missing from that graph.

## Run the shared service

The [Helm chart](../deploy/helm/depvoyage) runs the ingest service and the query hosts. From the root of the intended release checkout, use its package version for the image tag. Push the image to a registry the cluster can pull from.

```sh
release_version=$(python3 -c 'from depvoyage import __version__; print(__version__)')
docker build -f deploy/Dockerfile -t "registry.example/depvoyage:${release_version}" .
docker push "registry.example/depvoyage:${release_version}"
helm install depvoyage deploy/helm/depvoyage \
  --set image.repository=registry.example/depvoyage --set-string image.tag="$release_version" \
  --set query.origin=https://context.example --set query.issuer=https://id.example
```

Create three Secrets beforehand. Their names are in [values.yaml](../deploy/helm/depvoyage/values.yaml).

| Secret | Contents |
| --- | --- |
| `depvoyage-store` | `url`, a PostgreSQL connection URL |
| `depvoyage-publishers` | `policy.json` and any webhook secret files |
| `depvoyage-issuer` | `issuer.json` with [folder and group grants](IDENTITY.md#grant-access-by-group) |

Add an ingress with TLS and request limits, then allow it under `networkPolicy.ingressFrom`. Changes to `issuer.json` apply without a restart. Restart the ingest deployment after changing `policy.json`.

To try it on one machine, use a file as the store.

```sh
depvoyage-hub ingest --store store.sqlite --policy policy.json orders.bundle
depvoyage-hub sync --store store.sqlite --db graph.sqlite
depvoyage --db graph.sqlite impact_summary --service orders
```

### Withdraw a repository

For a lasting withdrawal, revoke the repository’s publishing authorization in the hub policy and restart ingest first. Then run `depvoyage-hub remove --store store.sqlite orders` as a hub operator, using `--store` or `DEPVOYAGE_STORE` to select the intended hub store. The next successful sync removes the repository from the default graph and its environment graphs. Review separate retention for backups and exported snapshots.

## Ask who is affected

Choose one starting input for `impact_summary` from `node`, `nodes`, `path` or `service`. It also accepts [a set of changed paths](CONTEXT.md#review-changed-files-with-an-agent) through `paths`. It returns total counts and one entry for each affected service or team, with its owners and a cited line. Follow `next_offset` for more pages. If `search_incomplete` lists a reason, more services may be affected.

`unresolved_calls` counts edges from visible folders whose target node is unresolved. While it is above zero, a service missing from the list may still be affected.

`file_history` lists recent commits for a file or folder. Fetch enough commits in CI, because a shallow clone has less history.

Counts cover only the folders the caller can read. A caller with narrow access sees a smaller number, with no hint about what was left out.

## Report on pull requests

`depvoyage-pr` compares the base and proposed commits, then asks the shared graph who uses the routes, topics and packages the change touches.

```sh
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite
```

The default command prints private Markdown. To send that detailed report to GitHub, set `GITHUB_TOKEN` and pass `--post owner/repository#number`. The command updates the first marked bot comment it finds in the first 3,000 comments. Otherwise it creates a comment. For count-only delivery, see [GitHub Checks and GitLab notes](#publish-checks-and-merge-request-notes). The [pull request workflow](../examples/ci/pull-request-impact.yml) shows remote reporting with a short-lived token. Use `--hub-url https://context.example/mcp` in place of `--graph graph.sqlite` and set `DEPVOYAGE_TOKEN` for a reader with [impact_summary access](../GATEWAY.md#limit-tools-and-check-service-health). Owner names appear as code, so the comment notifies nobody.

The report covers what static analysis can see. An empty report does not mean a change is safe.

### Choose PR gate checks

By default, with `--gate` the command exits 2 for an unknown starting point, incomplete traversal, stale repositories in the impact set, changed files with parse errors, parse errors anywhere in the visible graph queried for impact or missing owners. A broken subscriber can lose its only edge. This wider parse check can also hold on unrelated failures. Unresolved calls, compiler diagnostics and aggregate count limitations remain advisory here. Without the flag, the same gaps appear in the report.

To replace the default gate, specify every required check on the trusted CI command line. This example keeps all four defaults and adds compiler gaps.

```sh
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite --summary-only --gate \
  --gate-on coverage --gate-on changes --gate-on graph --gate-on owners --gate-on compiler
```

`coverage` checks traversal and snapshot flags, `changes` checks changed-file parse failures, `graph` checks visible parse failures and `owners` checks missing owners. The optional `unresolved` and `compiler` checks cover all visible unresolved calls and compiler gaps. A narrower list can allow a merge with incomplete evidence. Keep the list in trusted CI configuration. A custom list requires `--gate` and determines the exit decision, GitHub Check conclusion, summary and JUnit cases. An operating error still exits 2. Posting remains opt-in.

For two private `--git` snapshots, `path_coverage` counts changed Git paths, reviewed paths and omissions. Renames count as removal and addition. A reviewed path appears in the indexed comparison. Files that failed to parse in the proposed snapshot remain outside this count. JUnit includes the counts in the suite output even when all checks pass. A changed unsupported file, excluded path or mode-only edit can be omitted. Reports expose omission counts without the skipped names. The `coverage` check holds on `unreviewed_paths` or, for Git comparisons missing a usable inventory, `unverified_paths`. Filesystem-only comparisons label Git coverage unverified without an additional hold.

Refresh both revisions with the same current extractor and indexing options before comparing. Keep the previous snapshots separately if you need the older baseline. This refresh rebuilds the extracted facts. A shallow checkout omits boundary commits from co-change suggestions, so fetch more history when those suggestions matter.

Review the visible parse errors before upgrading a required PR job. Use the [separate governance gate](#enforce-the-release-policy) with an explicit release inventory for release decisions. A scoped PR result cannot establish complete inventory coverage.

A unique route that retains the same service boundary, method and normalized path appears under `route_moves`. Ambiguous matches remain candidates for review. Large local PRs read a single graph snapshot and merge affected paths across batches. Each batch of up to 100 nodes traverses the graph once. Citations are read as pages are consumed. No results are shared across connections or grants. Reports return at most 5,000 other services and flag omitted pages or groups with `service_limit`. With `nodes` grouped by service, `impact_summary` accepts `detail="files"` and returns whole `member_paths` lists within a 2,048-path page budget. Remote PRs use the aggregate interface for compatibility. When a repeated group lacks identities, its `files` count is a lower bound marked `files_lower_bound`. When the gateway supplies `snapshot_info.generation`, the PR client sends it as `expected_generation` on subsequent pages and batches. Older gateways that supply only `analysis.generation` still get a response-by-response comparison. A conflicting token or invalid page offset stops the report. Restart the entire review after checking the gateway and grants. A replica can keep the same oldest timestamp while newer shards change. Multi-request remote reports without a generation report `unverified_snapshot` and hold when `coverage` is selected. Refresh or synchronize after upgrading. Team grouping counts files and selects citations for that specific owner. A jointly owned file can appear in multiple groups.

### Check Cucumber steps

When a PR changes tracked `.feature` files, add Java step hints to the private JSON report. Use the language dependencies and two private `--git --code` indexes of the same single repository. Point the option at that Git root with both commits available. The shared graph can still supply impact analysis.

```sh
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite \
  --cucumber-repo /path/to/repo --json private-review.json --summary-only --gate
```

An omitted feature still triggers the default `coverage` check. Inspect `cucumber.base` and `cucumber.head` separately. Each side scans all recognized English steps in the changed files, including unchanged lines and background steps. A tag-only change can have identical matches. Verify tags, tables, hooks, scenario outlines and runner configuration separately. An empty `cucumber` object means no tracked feature paths changed.

Each step lists its line and up to two Java candidates with path, line and digest. A single candidate is `inferred`. Two or more are `ambiguous`. A missing candidate is `unresolved`. Placeholders such as `<quantity>` and step text over 2,048 characters are `unsupported`. A feature with no recognized steps reports `no_recognized_steps`. All other feature scans are partial.

The reader recognizes literal `io.cucumber.java.en` annotations, simple quoted strings, words, common numbers and one optional alphabetic ending. It skips custom parameters, regular expressions, dynamic annotation values and other unsupported patterns. The `unsupported_definitions` count only covers recognized annotations in retained Java. Runtime glue selection and bindings still need a Cucumber run. The command stops on non-regular features, more than 100 changed features, or over 8 MiB of feature input or 5,000 step lines per side.

Only enable this flag for authorized local reviews. It reads committed feature blobs, including tracked features outside normal parser coverage, and retained Java source. Private JSON identifies source locations. Count-only outputs and posted comments omit these hints.

### Count-only CI reports

From a trusted job with the base and head indexes and a read-only shared graph, run one of the following.

```sh
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite --summary-only
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite --job-summary --gate
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite --junit review.xml --gate
```

All three commands print counts and fixed guidance. The second appends a table to the file named by `GITHUB_STEP_SUMMARY` in GitHub Actions. The third writes JUnit XML for CI readers such as a GitLab test report. Collect the report even on a failed job. By default it includes four checks for incomplete analysis, changed files with parse failures, visible graph parse failures and services missing owners. XML failures reflect these checks even without `--gate`. Only the gate changes the advisory exit status. An operational failure can also exit 2 and may leave no new report. Use fresh output paths for every job.

The summary contains no source citations, paths or team names. Keep explicit `--output` and `--json` artifacts private. `--post` sends the detailed comment and cannot be combined with `--summary-only`. For a read-only job omit `--post`, `--github-check`, `--gitlab-mr` and all publishing credentials and permissions. An empty flag list covers only the available evidence.

## Check expected revisions

On a trusted query host, an operator with full graph access can compare the synchronized snapshot with an independent list of expected commits. Obtain the list from the release plan or CI records. Copying revisions from the graph under review would hide missing updates.

Save the following as `expected.json` outside indexed sources. Replace the illustrative hashes with full lowercase Git commit IDs. Use an empty environment for the default graph or the exact deployment environment for a deployed graph. Choose a positive maximum sync age in seconds.

```json
{
  "environment": "",
  "max_sync_age_seconds": 3600,
  "repositories": {
    "orders": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "cart": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }
}
```

```sh
depvoyage --db graph.sqlite enterprise-review --expect expected.json orders/api.py
depvoyage --db graph.sqlite enterprise-review --expect expected.json --json orders/api.py
```

The report includes the local sequence, sync timestamp, file and parse error counts, and expected and indexed revisions. Investigate missing, empty, pending, stale, rejected or mismatched publications. Reconcile unlisted repositories with the release plan. For an expired sync, refresh the query host. A future timestamp warrants a clock check. A recent sync can still contain an old publication.

The manifest checks expectations only. It never filters access. The draft can name every repository in the graph. Keep both inputs and output private. The command rejects `--allow`, an unsynchronized database or an environment mismatch. It provides no gateway endpoint. Use [scoped MCP queries](../GATEWAY.md) for delegated access.

A successful command can report gaps. A matching revision does not establish extraction coverage, field compatibility or consumer readiness. Keep approval with service owners.

## Track consumer migrations

Try the [Enterprise dashboard demo](https://linson007.github.io/depvoyage/enterprise-dashboard.html) with synthetic staging data. In a private dashboard, select the synchronized shared graph to open **Organization**. Check the environment, sequence, pending publications and service owners. The view covers the current query host’s graph. Check each deployment environment on its corresponding host.

With both a synchronized hub graph and `--review-state reviews.sqlite`, **Organization** also shows the active policy decision, evidence counts and migration stages. Recorded evidence can become outdated after a publication changes. Always check the current policy and supporting tests. The view is read-only.

Run `depvoyage web --graph graph.sqlite` as the operator. Choose **Enterprise review**, enter indexed paths and load or paste the expected JSON. Choose **Check coverage**. Filter to repositories needing attention and expand a row to compare commits. The dashboard request limit is 64 KiB including JSON encoding. Use the CLI for larger reviews. Standalone replicas without hub sync metadata offer **Team review** only.

For each displayed consumer, select a status and record the owner decision or test reference. The progress count requires both **Verified** and nonempty evidence. These entries are operator notes. They do not run tests or grant approval.

Choose **Save notes** and **Download Markdown** separately. Rerunning or leaving with unsaved work prompts for confirmation. Cancel to keep editing. A failed rebuild leaves the previous draft available. **Restore notes** checks the path set, environment, sequence, age policy, repository rows and listed consumers. A changed snapshot may require a new review. The downloaded JSON is editable and unauthenticated. Verify its contents independently. Keep it and the separately downloaded Markdown private. Neither download changes the graph or shares data with other operators.

## Administer a shared review

Use this workflow for a controlled pilot on one query host. The private dashboard and its **Enterprise review** notes remain local. The optional portal at `/review` uses the HTTP gateway and stores shared decisions separately. The gateway reads one synchronized graph and one local governance database. Multiple independent replicas do not share review history.

### Register a release

Use the trusted operator account on the query host. Keep the release plan, state, graph, issuer policy and audit outside checkouts in a service-owned directory with mode 0700. Run `umask 077`. Obtain the complete repository inventory, change paths, full base and head commits and expected consumer revisions from the release owner. The proposed head must be published on the graph being checked. Use an isolated candidate graph for pre-merge pilots. A normal default branch graph can still be at the base.

The example covers two repositories. Replace every synthetic ID and revision before use. Reviewer IDs are the pseudonymous `caller_id` values in the [gateway audit](../GATEWAY.md#deploy-for-separate-accounts). Verify the identity with the owner before registering it. Each repository has a business domain, an owner label, and one or more explicitly authorized reviewers. Listing a reviewer cannot grant repository access.

```json
{
  "version": 1,
  "change": "orders",
  "base": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "head": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "environment": "",
  "max_sync_age_seconds": 3600,
  "paths": ["orders/api.py"],
  "repositories": {
    "orders": {
      "domain": "Commerce",
      "owner": "team:shop/orders",
      "revision": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
      "reviewers": ["1111111111111111111111111111111111111111111111111111111111111111"]
    },
    "cart": {
      "domain": "Checkout",
      "owner": "team:shop/cart",
      "revision": "cccccccccccccccccccccccccccccccccccccccc",
      "reviewers": ["2222222222222222222222222222222222222222222222222222222222222222"]
    }
  }
}
```

Save as `release.json`. Install the checkout with the HTTP extra on the gateway host. Run these commands in the private state directory.

```sh
umask 077
depvoyage-governance --state reviews.sqlite register release.json
depvoyage-governance --state reviews.sqlite show
depvoyage-governance --state reviews.sqlite status --graph graph.sqlite
depvoyage-governance --state reviews.sqlite history cart --version 1
```

To inspect the active policy on the operator machine, run `depvoyage web --graph graph.sqlite --review-state reviews.sqlite` and open **Enterprise review**. Filter to repositories awaiting verification. **Reload policy** recomputes the check. The view is read-only and shows the complete registered domain. Never share the private dashboard link.

The newest registered version is active. Increase the version for every change to the plan, including reviewer changes. This starts a new set of decisions. Previous decisions remain accessible to the operator. Use separate state files and gateway instances for simultaneous release plans. The status command returns the private impact report and pending repositories. Expect exit 2 while reviews are outstanding.

### Start the shared portal

[Preview the review portal](https://linson007.github.io/depvoyage/review-portal.html) with a fictional registry, migration history, source citations and incident windows. This public sample accepts no credentials or updates. The following steps are for your own authenticated deployment.

Configure [federated identity](IDENTITY.md) and the [service account ceiling](../GATEWAY.md#streamable-http) first. Set the audience to `https://context.example/mcp` for this example. Terminate TLS at the same origin, preserve Host and Origin, disable caching and redact Authorization in the proxy. Keep the local bind address private. Use the graph for the plan's exact environment as the primary database.

```sh
python3 -m depvoyage.http_gateway --db graph.sqlite --policy uid-policy.json \
  --audit requests.audit.jsonl --federation issuer.json \
  --origin https://context.example --issuer https://id.example \
  --review-state reviews.sqlite
```

Open `https://context.example/review` and enter a short-lived access token. The browser holds the token in memory. Sign out before leaving a shared device. The portal accepts whole registered repository grants with `impact_summary` and the `depvoyage:read` scope. Narrower folder grants remain available through MCP. Search and source citations require `search_code` and `file_at` respectively, plus retained source. Every query, draft export and baseline download rechecks access.

The registry lists only visible repositories. Filter by name, domain, status or owner. Compare expected and indexed commits and expand **Migration history** for up to 50 recent entries. To record a decision, the token also needs **depvoyage:review** and the caller must be a registered reviewer for that repository. Enter a test or compatibility evidence reference before selecting **verified**. All authorized readers of that repository can read the reference. Do not paste credentials or information about inaccessible repositories.

Concurrent edits are checked against the last event number, policy version and publication digest. Reload the registry after a conflict. A newer publication at the same Git revision invalidates prior verification when its bundle changes. A failed audit write rolls back the update. Revocation applies to subsequent requests. Removing an old decision from a release requires a superseding update or a new policy version.

### Compare a local change with the shared graph

Select **Download scoped baseline** in the registry. Keep the JSON private. Move it to the local development machine through an approved channel and run the following command after refreshing the workspace.

```sh
depvoyage team-review --workspace shop --baseline baseline.json orders/api.py
```

The local report pairs the visible release pins with the last indexed checkout commits by repository name. A missing, different or unlisted checkout is flagged. Working tree changes can differ even when commits match. No local files or prompts are uploaded. Use the portal's **Change review** for visible callers on the published graph.

### Enforce the release policy

Run the gate directly on the trusted query host in a protected CI step. Supply the expected version, base and head from trusted release inputs. Keep this command and its state outside pull request control. Never give untrusted jobs direct graph or state access.

```sh
depvoyage-governance --state reviews.sqlite gate --graph graph.sqlite \
  --version 1 --base aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa \
  --head bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
```

Require exit zero for this check. Exit 2 holds a release. Treat every other failure as a hold too. The gate checks the declared environment, revision set, sync age, traversal and ownership gaps, parse errors, unresolved calls, publication provenance and latest verification for **every registered repository**, including the producer. An extra indexed repository also requires reconciliation. The gate reports the decision and snapshot identifiers without repository details. Keep these results within the release audience. Ordinary scoped queries stay advisory.

The operator supplies the repository inventory and changed paths. The gate cannot discover omitted repositories absent from both graph and plan, validate that the paths cover the full diff, authenticate a pasted test reference or prove compatibility. Require independent CI test results and owner approval. Run a fresh gate at release time. Its unsigned output is a local decision record. The CLI does not send registration or gate results to the gateway audit.

### Investigate a release window

For a deployed graph, set the exact environment, for example `prod`. Optionally include an `observations` list inside a registered repository. The following entry uses a synthetic artifact and a timezone-aware interval.

```json
{
  "artifact": "orders-2.7.1",
  "start": "2026-12-25T10:00:00Z",
  "end": "2026-12-25T10:15:00Z",
  "reference": "trace-batch-42"
}
```

Use **Incident timeline** to review observations in descending start order and filter by artifact, repository or reference. Enter the incident time in UTC to select intervals containing it. The start is inclusive and the end exclusive. These are operator-supplied records. Confirm deployment versions, traffic and time bounds against [runtime evidence](OPERATIONS.md). The portal cannot infer live exposure or incident cause from the default branch.

### Back up and upgrade

The portal is disabled until `--review-state` is configured. Existing MCP clients and indexes require no migration. Stop writes or use SQLite's backup API for consistent backups of the state database. Retain the corresponding graph, release plan, issuer policy and audit under the same access controls. Recheck grants, bundle identities and version before resuming after a restore. Do not point multiple Helm replicas at independent copies of the same review state. Use a single authoritative portal instance. Disable the portal by removing the flag and restarting the gateway.

## Inspect a query host

After synchronization, run `depvoyage web --graph /state/private/graph.sqlite` on a trusted machine. This is a private operator view of the complete local file. It does not apply gateway folder grants. Keep the URL private. The dashboard never needs store credentials.

Choose **Hub & freshness** to inspect the environment, local sequence, last successful sync, last graph update and publication times. Pending rows show the revision still awaited. Rejected bundles and stale replica shards are flagged. Reload the status after the next sync. Use **Services** and **Packages** to investigate the effects of a stale dependency.

A sync compares the repository manifest with local state, including revisions and bundle digests. A restored store can reuse old sequence numbers. The next sync reconciles those entries and removes repositories missing from the restored store. Back up the store before a restore and check the resulting list.

## Operate it

Publishers send complete fact bundles for their repositories. On sync, each query host stores the whole graph for its selected environment in SQLite. Sync compares repository manifests, applies changed bundles and refreshes links across the graph. Measure memory, storage and sync latency with representative bundles before expanding the pilot. The test matrix exercises the hub with SQLite. Cluster validation with PostgreSQL is a staging step.

- **Freshness** `index_status` lists `stale_repositories`, where a newer commit is known or the last facts were unusable. `depvoyage-hub status` lists published bundles under `repositories`. Check `pending` and `deployments` separately for repositories without a published bundle.
- **Metrics** Watch request errors, latency, graph age and `depvoyage_hub_sync_age_seconds` on the metrics port. An idle sync updates only the sync timestamp.
- **Audit** `python3 -m depvoyage.audit_export` writes each record to standard output as JSON lines or CEF and remembers its position. After a crash it can repeat a record, so remove duplicates downstream if that matters.
- **Upgrades** The hub accepts facts only from the same index format. Upgrade the hub and builds together when the format changes, then republish each repository.
- **Backups** Back up PostgreSQL. Query hosts rebuild their graph from it.

## What is not covered

- C#, Ruby, PHP, Scala, Rust, Swift and Terraform are not analyzed. Repositories in those languages appear only through formats such as OpenAPI, GraphQL and SQL.
- Calls whose address is known only at run time stay unresolved. Add [trace evidence](../README.md#add-partner-and-runtime-evidence) for those.
- URL prefixes kept in a separate Spring Cloud Config repository are not applied, so calls to those services can be missed. A URL variable that is assigned more than once also stays unresolved.
- Render and lint the Helm chart, then validate the image, chart, PostgreSQL and your identity provider together in staging.

## Publish checks and merge request notes

By default `depvoyage-pr` posts nothing. In a trusted job with a single root Git checkout indexed at the proposed commit, choose a destination. Both delivery modes require a single 40-character lowercase Git commit ID at the index root. Replace the sample targets and database paths. Use `--summary-only` for count-only logs.

```sh
depvoyage-pr base.sqlite head.sqlite --graph shared.sqlite --summary-only --github-check owner/repository
depvoyage-pr base.sqlite head.sqlite --graph shared.sqlite --summary-only --gitlab-mr '123!45'
```

The [GitHub Checks API](https://docs.github.com/en/rest/checks/runs) needs a trusted `GITHUB_TOKEN` with checks write access and uses `GITHUB_API_URL` or the public API. Rerun on each new commit. Each invocation creates a completed neutral check, or success or failure with `--gate`. Configure required checks independently in the repository. For detailed private Markdown, `--repository-url https://github.com/owner/repository` links contract candidates to the pinned base or head file. Verify the target repository and audience first. Shared graph evidence stays unlinked. JSON includes suggested reviewers and changes to the set of reachable contract nodes.

For the [GitLab notes API](https://docs.gitlab.com/api/notes/) set `GITLAB_TOKEN` for a dedicated account with API and merge request note access. `CI_API_V4_URL` defaults to the public GitLab API. The command checks the current merge request head before writing and updates its own marked note. A concurrent push can still race the write. Serialize jobs and rerun on updates. The note identifies the reviewed commit. Use the job exit status with `--gate` for enforcement.

Both destinations receive counts and fixed guidance. The existing `--post` option shares detailed Markdown. Test with disposable projects before wider rollout.
