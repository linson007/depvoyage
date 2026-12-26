# Shared access on Linux and macOS

The 1.x local workflow is stable. Treat shared deployment as a controlled pilot. Before rolling out an upgrade, [rehearse recovery](architecture/READINESS.md#upgrade-and-rollback), compare tool grants and verify that each test identity can read only its authorized evidence. Retest with tokens issued and revoked by the intended provider.

For a single trusted developer, use the standalone server in [the README](README.md). For multiple OS accounts on one host, the optional gateway owns the database. Agents run a stdio relay that only needs access to a Unix socket.

The retained-line fallback for `get_evidence` applies only to the local `--review-tools` server. Gateway clients still need a stored fact excerpt or a separate grant for `file_at` to read retained source.

The gateway reads the connecting process's effective UID using [Linux SO_PEERCRED](https://man7.org/linux/man-pages/man7/unix.7.html) or [macOS getpeereid](https://developer.apple.com/library/archive/documentation/System/Conceptual/ManPages_iPhoneOS/man3/getpeereid.3.html). Each request opens a new connection, reloads the policy and uses a fresh read-only database connection. A policy change applies to the next request. In-flight calls can complete.

To require both a trusted Unix account and a signed access token, see [federated access](architecture/IDENTITY.md).

## Sharing imported evidence

Import [Graphify and Repowise exports](architecture/PROVIDERS.md#use-existing-exports) as the database operator. Agents behind the gateway can use `provider_status`, `explore_dependencies`, `provider_evidence` and `plan_business_change` against the resulting snapshot. A relationship needs both its source and peer files in the caller’s scope. If one side is absent, the agent cannot retrieve that link by its evidence key.

Keep [live provider queries](architecture/PROVIDERS.md#live-lookups) and dashboard generation under operator control. Neither command authenticates against the socket. The private dashboard's repository filters, including **API & events**, work within the entire index opened by the operator. Gateway grants govern gateway sessions. A generated HTML file contains the evidence visible when it was created. Revoking a grant cannot retract a copy already shared.

## Try it under your own account

From the repository root, use a new private directory for this exercise.

```sh
mkdir -m 700 .depvoyage
python3 -m depvoyage --db .depvoyage/example.sqlite index example
printf '{"users":{"%s":["fulfilment"]}}\n' "$(id -u)" > .depvoyage/policy.json
python3 -m depvoyage.gateway serve --socket .depvoyage/mcp.sock \
  --db .depvoyage/example.sqlite --policy .depvoyage/policy.json \
  --audit .depvoyage/requests.audit.jsonl
```

In another terminal, start the relay or configure your MCP client with absolute paths.

```json
{
  "mcpServers": {
    "depvoyage": {
      "command": "/path/to/.venv/bin/python",
      "args": ["-m", "depvoyage.gateway", "relay", "--socket", "/path/to/.depvoyage/mcp.sock"]
    }
  }
}
```

Ask for the impact of order cancellation. Only evidence originating under `fulfilment/` is visible. Add `partners` to the folder list and repeat to include the guide. Replace the list with `[]` to revoke access. Stop the gateway with Ctrl-C.

## Deploy for separate accounts

- Run the gateway and indexer as a dedicated service account. Keep code, Python environment, policy, database, audit file and parent directories protected from client writes. Keep the database and log private to the service account (0600). Exclude all service state from the indexed inputs. Avoid sharing an OS account across users.
- Put the socket in a separate service-owned directory with group traversal permission and no group or public writes. Use the intended client group for the socket (0660). Check group ownership after startup. Grant clients read access to a trusted copy of the relay code. Do not grant database or checkout access through that group.
- Map numeric UIDs to **exact folders**. With a parent of Git checkouts, each top-level folder represents one checkout. Use a longer path such as `platform/services/orders` to share part of a monorepo. A single Git root uses directories inside that checkout. Root-level files are invisible. Example policy for two accounts follows.

```json
{"users":{"1001":["orders","warehouse"],"1002":["shipping"]}}
```

- Update the service-owned JSON policy by atomic replacement. Empty or invalid grants, unknown UIDs and unreadable policies deny access. Review grants when a directory or UID changes ownership. Allowed source lines can still mention other services. Shared identifiers such as topic names can connect permitted sources.
- The audit file records UID, timestamp, method, recognized tool, processing duration and outcome for tool calls, denied requests and transport rejections. Verified tokens also supply a stable `caller_id` computed as the SHA-256 digest of Python’s default JSON serialization of the issuer and subject pair. Treat this as pseudonymous data. An unauthenticated HTTP rejection has no caller ID. Arguments and returned data are excluded. If the log cannot be written, the gateway withholds tool results. Rotate it in a protected directory. Local logs can be modified by the service account.
- The relay accepts newline-delimited MCP messages up to 64 KiB. The default is 16 active queries. Pending reads use a separate bounded pool and a five-second message deadline. Configure 1–128 with `--workers`. See [capacity testing and rollout](architecture/TEAM.md). Keep the socket local. The optional token check runs on the same host. For SSH session selection and publishing read replicas, see [operations](architecture/OPERATIONS.md).

## Streamable HTTP

Install the optional `http` extra. Configure the [issuer policy](architecture/IDENTITY.md) with audience `https://context.example/mcp`, trusted public keys, subject grants and issuer `https://id.example`. Grant the dedicated service UID only the folders the server may expose. Each request intersects that ceiling with the authenticated subject's folders and requires the `depvoyage:read` scope.

```sh
python3 -m depvoyage.http_gateway --db "$DB" --policy "$UID_POLICY" --audit "$AUDIT" \
  --federation "$ISSUER_POLICY" --origin https://context.example --issuer https://id.example --port 8177
```

The [Commerce portal demo](https://linson007.github.io/depvoyage/review-portal.html) is a static, read-only example. It accepts no access tokens.

Add `--review-state reviews.sqlite` to enable the optional [shared Enterprise portal](architecture/ENTERPRISE.md#start-the-shared-portal). Register a plan first. Serve `/review` and its assets and API on the gateway origin. Only registered whole-repository grants participate. Updates require the additional `depvoyage:review` scope and the registered caller ID. Access to MCP stays read-only. The private `depvoyage web` server and its Find in Files view are separate and must never be proxied.

When the issuer policy alone should decide access, replace `--policy` with `--token-grants-only`. Every request still needs a valid token.

The service binds to 127.0.0.1 unless you pass `--host`. It accepts 32 concurrent connections. Change that with `--concurrency`. Terminate TLS at a trusted reverse proxy, preserve the public Host, enforce body, rate and timeout limits, and disable logging of authorization headers and request bodies. Expose POST `/mcp` and GET `/.well-known/oauth-protected-resource/mcp` and `/.well-known/oauth-protected-resource`. Any Origin header must exactly match the configured origin. The external authorization server handles client registration, interactive sign-in and token issuance. Use a short-lived access token in the Authorization bearer header. Never place credentials in URLs.

This stateless [MCP HTTP transport](https://modelcontextprotocol.io/specification/2025-06-18/basic/transports) accepts JSON requests with Accept listing both application/json and text/event-stream. It supports version 2025-06-18, JSON responses and 202 for accepted notifications. GET streams are disabled. [Resource discovery](https://modelcontextprotocol.io/specification/2025-06-18/basic/authorization) points to the configured issuer. Verify user revocation, key rollover and audit availability with the actual proxy and identity provider before rollout.

Impact responses summarize visible parse errors and compiler gaps separately from traversal. `analysis.working_tree` remains `unchecked`. Gateway reads never check files on the operator’s disk. Local and remote views can differ with folder grants. For a required release decision, check the complete declared scope on the trusted query host with the [governance gate](architecture/ENTERPRISE.md#enforce-the-release-policy). Upgrade and restart clients and servers for the additional fields. Older gateways may lack timestamps or file membership detail.

## Limit tools and check service health

Review existing `locate_code` grants before rollout. Its `auto` task can reveal visible indexed locations, digest and commit IDs, configuration citations, topic names and database identifiers. The `incident` task can include individual observation records. It can resolve a frame against visible indexed paths without opening a client path. Grant `@runtime` separately for synchronized telemetry. Use `reconcile` to see grouped signals. Service associations use visible mappings. A visible client edge can still name an external target. Each inferred Spring path also requires access to its supporting configuration. Compact stdio now lists 12 tools including `locate_code`. This leaves gateway allowlists unchanged. Restart the gateway and test both allowed and excluded paths after refreshing and republishing indexes.

The 1.1 registry adds `explain_dependency`, `suggest_tests`, `check_policy` and `simulate_proposal`. Review grants before upgrading. These tools can reveal visible graph paths, test files, declared policy excerpts and current consumers respectively. A requirement alone can now select mapped implementation files for `review_change`. Restricted calls exclude the private comparison baseline. A generation is scoped to the visible folders. Pin subsequent paged queries using `expected_generation` and restart on rejection. The local `--review-tools` and `--compact` profiles restrict discovery and calls in that stdio session. Neither profile applies gateway grants. Only the local focused profile can fall back to retained source when `get_evidence` finds no matching fact excerpt. Grant `file_at` separately for retained source over the gateway.

Both `plan_business_change` and `review_change` can include native caller and ownership evidence for an exact proposed removal. Review access to both tools before restarting shared servers. Grant `review_change` only to readers authorized for both change impact and declared policy evidence in their visible folders. The combined tool includes these results even if the individual tool names are absent. For impact alone grant `impact_summary`. Restart after upgrading and check discovery under each grant.

A UID or federated subject may keep its existing folder array for all tools or use an object like this one.

```json
{"users":{"1001":{"folders":["orders"],"tools":["index_status","find_path"]}}}
```

When adding [file review](architecture/CONTEXT.md#review-changed-files-with-an-agent) to an existing allowlist, check each permission separately. For example, `list_files` returns visible paths and digests, `impact_summary` reports candidate dependents and `file_at` reads retained source. A local `serve --compact` configuration connects directly to an index and does not apply gateway policy.

The optional environment on `reconcile` is a freshness comparison. The reply can include all visible environments. Isolate sensitive telemetry using the same folder grants as other evidence. Grant `reconcile` separately for guided incident follow-up.

The PR client uses `impact_summary` with `--hub-url` and a bearer token from `DEPVOYAGE_TOKEN`. Check [remote coverage and generation handling](architecture/ENTERPRISE.md#choose-pr-gate-checks) before enabling a required job.

Review guidance shares the caller’s visible index. Policy conditions, mapping suggestions and test commands can reveal visible declarations. Keep review output private and verify missing dependencies with owners. No additional tool grants are required.

For tools with `offset` or `after`, pass the first response’s `snapshot_info.generation` as `expected_generation` on subsequent calls. For older impact servers, compare `analysis.generation` across responses. The identifier varies with graph generation and folder grants. Restart on a change. Refresh older indexes and republish replicas before requiring this check. Previous local caller records are excluded from scoped queries.

Both folder lists and tool lists intersect when federation is enabled. Clients see only allowed tools. Request `GET /health` with the same bearer token and `index_status` permission for visible file and parse error counts, mode and last completed refresh. Expose that path only through the same protected proxy. Monitor the timestamp separately because a successful read can serve a stale snapshot.

Pass `--metrics-port 9177` for Prometheus request counts, latency and index age. The endpoint has no sign-in, so keep it on a private network. Use the [audit exporter](architecture/ENTERPRISE.md#operate-it) to send records to your log platform.

Use one writer per audit path. Each record is flushed to disk before its result is returned. Concurrent requests can share one flush. At 64 MiB the gateway renames the segment with a timestamp and starts a new private file. Archive or delete completed segments under your retention policy and monitor free space. Rotation alone does not cap total disk use.
