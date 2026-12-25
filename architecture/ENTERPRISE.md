# One service graph for many teams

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
      "database": "orders-primary"
    }
  ]
}
```

Only `name` and `path` are required. Paths are relative to the file. A repository can declare services only inside its own folder.

- **Topics** join by name across all services until you set `kafka_cluster`. Set it wherever two clusters reuse a topic name.
- **Tables** stay separate for each service until you set `database`. Services with the same value share tables.
- **Owners** come from this file, then CODEOWNERS and Backstage `catalog-info.yaml`.

## Publish from each repository

Create one key per repository and give the public half to the hub administrator.

Install the hub extra from PyPI with Python 3.13.

```sh
python3 -m pip install "depvoyage[hub]==0.10.0"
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

Bundles leave out source text. Pass `--excerpts` to include the cited lines, or see [source search](#share-searchable-source). The hub compares commit timestamps. When timestamps tie, only the same revision or a direct child of the stored revision can update the graph automatically. Review other tied revisions before overriding the selection. To accept a rollback, run `depvoyage-hub ingest --replace`.

No build system access? Run `python3 -m depvoyage.checkouts repos.json /srv/checkouts` to keep a set of approved clones up to date, then index that folder.

### Link shared libraries

A change to library source reaches every service that depends on its package. For exact uses, import a [SCIP index](PROVIDERS.md) before `export`. Published symbols then join across repositories, whatever version each one uses.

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

The hub keeps the 20 newest commits of each repository and every deployed one. A deployment of an unpublished commit stays pending until its bundle arrives. A repository with no recorded deployment is missing from that graph.

## Run the shared service

The [Helm chart](../deploy/helm/depvoyage) runs the ingest service and the query hosts. Build the image first.

```sh
docker build -f deploy/Dockerfile -t registry.example/depvoyage:0.10.0 .
helm install depvoyage deploy/helm/depvoyage \
  --set image.repository=registry.example/depvoyage --set image.tag=0.10.0 \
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

## Ask who is affected

Choose one starting input for `impact_summary` from `node`, `nodes`, `path` or `service`. The [source checkout also accepts a set of changed paths](CONTEXT.md#review-changed-files-with-an-agent) through `paths`. It returns total counts and one entry for each affected service or team, with its owners and a cited line. Follow `next_offset` for more pages. If `search_incomplete` lists a reason, more services may be affected.

`unresolved_calls` counts calls in the visible folders whose target could not be worked out. While it is above zero, a service missing from the list may still be affected.

`file_history` lists recent commits for a file or folder. Fetch enough commits in CI, because a shallow clone has less history.

Counts cover only the folders the caller can read. A caller with narrow access sees a smaller number, with no hint about what was left out.

## Report on pull requests

`depvoyage-pr` compares the base and proposed commits, then asks the shared graph who uses the routes, topics and packages the change touches.

```sh
depvoyage-pr base.sqlite head.sqlite --graph graph.sqlite
```

It prints a report and posts nothing unless you pass `--post owner/repository#number`. Later runs update the same comment. The [pull request workflow](../examples/ci/pull-request-impact.yml) shows the full setup with a short-lived token. Owner names appear as code, so the comment notifies nobody.

The report covers what static analysis can see. An empty report does not mean a change is safe.

With `--gate`, the command exits 2 for an unknown starting point, incomplete traversal, stale repositories in the impact set, changed files with parse errors, parse errors in reached services or missing owners. Unresolved calls across the whole graph are advisory. Without the flag, the same gaps appear in the report.

## Inspect a query host

After synchronization, run `depvoyage web --graph /state/private/graph.sqlite` on a trusted machine. This is a private operator view of the complete local file. It does not apply gateway folder grants. Keep the URL private. The dashboard never needs store credentials.

Choose **Hub & freshness** to inspect the environment, local sequence, last successful sync, last graph update and publication times. Pending rows show the revision still awaited. Rejected bundles and stale replica shards are flagged. Reload the status after the next sync. Use **Services** and **Packages** to investigate the effects of a stale dependency.

A sync compares the repository manifest with local state, including revisions and bundle digests. A restored store can reuse old sequence numbers. The next sync reconciles those entries and removes repositories missing from the restored store. Back up the store before a restore and check the resulting list.

## Operate it

- **Freshness** `index_status` lists `stale_repositories`, where a newer commit is known or the last facts were unusable. `depvoyage-hub status` shows every stored repository.
- **Metrics** Watch request errors, latency, graph age and `depvoyage_hub_sync_age_seconds` on the metrics port. An idle sync updates only the sync timestamp.
- **Audit** `python3 -m depvoyage.audit_export` writes each record to standard output as JSON lines or CEF and remembers its position. After a crash it can repeat a record, so remove duplicates downstream if that matters.
- **Upgrades** The hub accepts facts only from the same index format. Upgrade the hub and builds together when the format changes, then republish each repository.
- **Backups** Back up PostgreSQL. Query hosts rebuild their graph from it.

## What is not covered

- C#, Ruby, PHP, Scala, Rust, Swift and Terraform are not analyzed. Repositories in those languages appear only through formats such as OpenAPI, GraphQL and SQL.
- Calls whose address is known only at run time stay unresolved. Add [trace evidence](../README.md#add-partner-and-runtime-evidence) for those.
- URL prefixes kept in a separate Spring Cloud Config repository are not applied, so calls to those services can be missed. A URL variable that is assigned more than once also stays unresolved.
- The chart was rendered and linted. The image and the chart have not been run on a cluster. Test both in staging, along with your identity provider.
