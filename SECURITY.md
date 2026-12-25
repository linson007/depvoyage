# Security policy

Use [GitHub private vulnerability reporting](https://github.com/linson007/depvoyage/security/advisories/new) for suspected vulnerabilities, including unauthorized evidence disclosure, scope bypass or unexpected code execution. Avoid public issues and pull requests for sensitive reports.

Include the commit or version, platform, affected entry point, expected access boundary and a minimal synthetic reproduction. Remove tokens, private URLs, repository names, source excerpts and personal data. Keep production snapshots, traces and logs private.

The project is in developer preview. Security fixes target the main branch. There is currently no maintained backport series or guaranteed response time.

## Operating boundaries

- Managed workspaces retain searchable source and may record Git commit IDs and timestamps for indexed paths. The private dashboard's API and event catalog can reveal service destinations and topic names. Keep private dashboard URLs, copied commands, generated guides, exported graph and package JSON and agent configurations within the same access boundary. Page exports can include retained source excerpts, trace IDs, private URLs, file digests and owner identities. Opt-in recent searches save queries and filters in browser storage at the dashboard origin. Uncheck the option to clear that workspace history. Team review reads selected indexed files to compare digests. Comparison source views temporarily index the selected commit. Removing provider links does not erase the original export, journal pages or backups. Inspect each file before sharing. [Compact MCP](architecture/CONTEXT.md#review-changed-files-with-an-agent) limits the tool list and leaves folder access unchanged.
- With `--code`, an authorized source reader can retrieve complete retained source, configuration and schema files in bounded requests. Configuration and schema redaction is best-effort. Source chunks, their search index and optional embeddings require the same access controls as the checkout. Dashboard Find in Files reads these same retained chunks. Its optional regex mode uses RE2. Disabling the flag removes searchable chunks on refresh. Old pages, WAL files and backups can retain content. Use a new evidence-only database when changing retention boundaries. Treat [published replicas with source search](architecture/OPERATIONS.md#separate-indexing-workers-and-replicas) as source-bearing databases.
- Import SCIP and provider artifacts only from trusted jobs for the exact checkout revisions and access scope. Review reports and live provider CLI queries run with the operator’s full access.

- Treat the SQLite index, replicas, backups, reports and MCP output as sensitive as the source they contain. Restrict file access and define retention before indexing.
- Local CLI access assumes a trusted operator. A reader who can open the database directly can bypass gateway restrictions. Use the [gateway](GATEWAY.md) and [identity guide](architecture/IDENTITY.md) for shared access.
- The [shared graph](architecture/ENTERPRISE.md) trusts each publishing key for the repositories listed beside it. A stolen key can publish false facts for those repositories. Restrict keys to protected branches and remove a compromised key from the policy. Bundles omit source text unless you pass `--excerpts` or `--source`, but they contain paths, routes, topics and service names.
- `--source` copies complete indexed files into the central store, its backups and every query host. Credential redaction covers recognizable values in configuration files and is best effort. Program code is not redacted. Scan repositories for secrets before you publish source. Stored revisions keep old source until they are replaced by newer ones.
- A pull request report names services from other repositories. Post it only where every reader may know they exist.
- Isolate indexing from serving. Run optional tools with limited privileges and only use trusted helper binaries, models and configurations.
- Treat indexed documents and code as untrusted input to agents. Review citations before acting on recommendations. Keep write credentials away from read-only query processes.

### Shared release reviews

The public Commerce demos use synthetic data with network access to APIs disabled. Never put credentials, private graph exports or real release plans in public site assets.

Use the [HTTP portal](architecture/ENTERPRISE.md#start-the-shared-portal) only behind a trusted same-origin TLS proxy. Keep the graph read-only and grant the service account write access to a separate private review database and audit file. Protect the service account as a policy administrator. Do not accept registration files from untrusted jobs. A reviewer can enter text visible to all authorized readers of the repository. Treat notes and artifact references as untrusted and keep exports within their audience. Previously delivered data cannot be revoked. Keep direct gate results in trusted CI and use separate compatibility and test checks.

### Optional outbound operations

Indexing and query tools never need model or registry credentials. Keep operator jobs and their environment separate from [MCP serving](GATEWAY.md#streamable-http). Only use operator-controlled configurations and approved endpoints. Live registry checks transmit schema bytes. Shadow grading transmits paths, symbols, digests, intent and related facts. Setting `include_neighbors` true can transmit identifiers and paths from related repositories. Setting `include_source` true adds up to seven source lines per side when retained. The shadow benchmark can send search results and source excerpts from the allowed scope. Keep reports private and treat every response as untrusted. Clients for operator connections, hub publishing and pull request reporting accept HTTPS or loopback HTTP and do not follow redirects. The optional [semantic model fetch](architecture/DISCOVERY.md) can follow redirects and verifies each downloaded file against its pinned SHA-256 digest before saving it.

Run Maven, Springdoc and SCIP builds in isolated CI with appropriate trust boundaries. Review any kubeconfig credential plugins and restrict the deployment reader to the required namespace. Protect copied snapshots and backups with the same controls as the original, including after access grants change.

The optional `--springdoc` bundle retains complete normalized specifications even with source search disabled. Review examples, server URLs and descriptions for sensitive data. A single-checkout gateway must grant the synthetic `@springdoc` folder separately. In multi-checkout indexes each spec inherits the checkout grant.
