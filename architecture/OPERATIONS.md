# Operating change and incident reviews

The following commands are for a pilot on trusted machines. Refresh older indexes before querying. For a reproducible example, run the [warehouse replay](INVESTIGATION.md#try-the-warehouse-example) first and keep the same shell.

For release-specific investigations, [pin each checkout to the deployed commit](CONTEXT.md#choose-the-right-revision). For a proposed change, [compare independent base and head indexes](CONTEXT.md#review-a-change) before checking compatibility.

## Troubleshoot a busy local workspace

For local dashboard and CLI indexes, keep the private dashboard directory on a local disk. Each workspace uses one SQLite database in WAL mode. A refresh stages changes before taking the write transaction. Readers can keep using the previous commit. An update to a different workspace can run concurrently.

1. Check the full path under **Manage → Workspaces** and [select the same workspace](../README.md#select-a-workspace) in the CLI. Check for an active refresh on that workspace. Let it finish or cancel it before commit. A running `--watch` session skips busy cycles.
2. If the first refresh after upgrading reports a lock, close older dashboard, watch and MCP processes that use the index. From the workspace root, run `depvoyage refresh` once to complete the WAL transition. Restart those processes using the updated installation.
3. From the same root, run `depvoyage doctor` and check the refresh time and parse errors. If locks persist, check for other writers and verify the location of `--home`. Leave SQLite’s `-wal` and `-shm` files in place.

For [selective refreshes](../README.md#refresh-individual-repositories), check the timestamp of each repository involved in the review. A recent update to one checkout says nothing about unindexed edits in its callers.

## Investigate a deployment

For an interactive read of an indexed request, open [Incidents in the private dashboard](INVESTIGATION.md#investigate-a-trace-in-the-dashboard). Choose a trace to see the diagnosis, recorded events and possible source callers.

```sh
python3 -m depvoyage.investigate --db "$lab/db" aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa staging \
  --html "$lab/incident.html"
python3 -m benchmarks.benchmark_incidents
```

The first command emits JSON and a private, self-contained HTML report. It refuses to overwrite an existing report. Use repeated `--allow` flags to restrict an operator export. Sharing a report shares the included data even after access is revoked.

The MCP tool `diagnose_incident` includes candidate sources and prior failures. Inspect each finding in this order.

1. Check whether the trace is complete and whether the current revision matches the deployment. The converter accepts a full 40- or 64-digit Git hash in OTLP resource `service.version`. A normalized span can carry that hash in `revision`. Tags and shortened hashes do not establish a match.
2. Review `sources`. A frame uses the exact index-relative path, including the repository folder in a multi-checkout index. A normalized span can include `"frame":{"file":"warehouse/release.py","line":9}`. The converter looks at code file and line attributes and the innermost usable relative Python traceback location within the last 8 KiB of each exception stack. It keeps one location, never the stack text. Absolute paths and parent traversal are ignored during conversion. The line needs an indexed excerpt or a verified position within retained source. For a pasted stack frame, use [automatic lookup](CONTEXT.md#automatic-lookup) and check ambiguous paths separately. The 400-character record limit still applies.
3. Each source can show an indexed revision and deployment state. In Git mode, `changed_from` identifies the first parent when the line is in a current-side change at the indexed HEAD. A mismatch suppresses change attribution. Unknown deployment means the change is a lead only. The indexer checks at most 100 modified supported files per changed repository, skipping JSONL. It stores hunk coordinates, omitting patch text and commit messages. New files, deletions, renames, older history and missing parents can leave no marker. The Git benchmark's blob counters exclude Git's own diff reads.
4. Python calls such as `requests.post("https://wms.example/release", timeout=float(os.getenv("WMS_TIMEOUT")))` create a `timeout_for` edge. A numeric `WMS_TIMEOUT=1` in the same folder's `application.properties` supplies a `timeout_value` edge. Matching keys end in timeout with a dot or underscore separator and optional ms or seconds suffix. Values may end in ms or s. Up to five declarations per call are returned. This is a naming convention. A properties file cannot establish the actual process environment, units or overrides.
5. For the first ten findings, up to three earlier traces can appear in `prior_failures`. The engine reads up to 100 earlier visible records with trace IDs for the same environment and service, including spans and logs. Within that window it looks for the same URL, HTTP method and failure class or HTTP error category. A missing verb matches only another missing verb. These are historical observations. They never determine the current diagnosis.

### Optional local prioritization

Install mlx-lm in a separate compatible environment and pass `--model-path /trusted/local/model` to `python -m depvoyage.investigate`. The CLI sets offline mode and offers up to 30 existing observations or source candidates. It accepts at most three valid numeric selections and rechecks selected source digests before displaying excerpts. Invalid output produces no model priorities. The model cannot issue queries, execute remediation or override the deterministic diagnosis. There is no model dependency in the MCP gateway. A selected HTTP call with one matching caller triggers a backward code slice of up to three hops. The model may select up to three follow-up citations from twelve visible upstream locations. The two rounds prioritize evidence. They do not establish execution or change the diagnosis.

## Continuous ingestion

Publish one complete OTLP trace or log export as a new `.otlp.json` file by atomic rename. The same private directory can contain reduced `.incident.jsonl` batches. Avoid duplicate spans across files. Keep the directory outside source control. The polling worker checks for replacements, filters by environment and expires records. Restrict access to `@incidents` as described in [the runtime guide](INVESTIGATION.md#bring-runtime-evidence-into-a-local-index).

```sh
python3 -m depvoyage.sync /srv/checkouts --db /srv/private/live.sqlite --wal \
  --incidents /srv/private/batches --environment production --interval 10 --max-age 3600
```

A collector or export job must write the files. There is no network ingestion listener. Direct `.otlp.json` ingestion accepts `resourceSpans` and `resourceLogs`. Convert metrics, Alertmanager and Kubernetes exports to `.incident.jsonl` first with [the incident converter](INVESTIGATION.md#bring-runtime-evidence-into-a-local-index).

## Separate indexing workers and replicas

On each worker, group non-overlapping repository checkouts under a parent directory. Preserve globally unique top-level names. Use identical code, parser, compiler and embedding settings. For example, one worker can index the orders and payment repositories while another indexes warehouse and shipping.

```sh
python3 -m depvoyage --db /private/part-a.sqlite index /srv/group-a --git
python3 -m depvoyage --db /private/part-b.sqlite index /srv/group-b --git
python3 -m depvoyage.publish_index --output /private/replica.sqlite /private/part-a.sqlite /private/part-b.sqlite
```

Transfer only trusted, complete SQLite snapshots using your existing secure distribution process. Use the online backup API for an active writer. A raw database copy can omit WAL transactions. The publisher reads a transaction per shard, checks compatibility, preserves the oldest refresh timestamp and runs SQLite integrity checks before atomic replacement. A damaged or incompatible shard is quarantined. The publisher carries forward its last good copy when compatible and when its checkouts are unclaimed. With `--strict`, any quarantined shard aborts publication. Overlapping checkout prefixes always abort publication. Generated host-local files and imported provider links are omitted and counted in the JSON report’s `omitted` field. Files that failed to parse stay listed in `parse_errors`.

The replica keeps searchable source chunks and available chunk embeddings only when all accepted shards and any carried-forward data have source search enabled. Review [source retention](CONTEXT.md#locate-code-and-request-small-slices) before distributing these snapshots. Use single-host sync for generated live telemetry. Static incident fixtures under ordinary repository grants are supported.

Use a private local directory and one publisher per destination. Keep the replica read-only. Existing readers can finish on the old file and new connections see the new snapshot. Re-publish the last trusted shard set to roll back. A failed build leaves the previous replica in place. Independent workers do not share one transaction across hosts. No scheduler, network replication or automatic leader election is included.

To publish from many builds without collecting databases, use the [shared service graph](ENTERPRISE.md).

## Remote MCP access

Run [the gateway](../GATEWAY.md) against a local replica on each machine. Keep access policies, issuer verification and snapshot versions aligned. Provision a restricted SSH command named `depvoyage-relay` that runs the normal relay on each server under the intended OS identity. Install DepVoyage in the virtual environment on each relay host. An administrator can install this wrapper with appropriate ownership and restrict the SSH account to it.

```sh
#!/bin/sh
exec /opt/depvoyage/.venv/bin/python -m depvoyage.gateway relay --socket /run/depvoyage/mcp.sock
```

With federation, configure the relay's private token path and service UID separately on each host. Use preverified SSH host keys. In the MCP client use the absolute path to a Python interpreter with DepVoyage installed with arguments `["-m","depvoyage.remote","primary-alias","secondary-alias"]`. Only use trusted SSH config aliases. The launcher probes gateways in order and starts one stdio session. A denial or malformed response stops selection. A connection failure can advance to the next alias. If the active session drops, reconnect to select again. No submitted tool call is replayed. A ping confirms transport and access, not snapshot freshness. Check `index_status` before acting. Rehearse failover, identity revocation and clock skew on staging hosts before production.

## Change gate

Use this gate to evaluate a business requirement against declared partner policies. For pull request coverage, [choose checks with `depvoyage-pr --gate`](ENTERPRISE.md#choose-pr-gate-checks). For a registered release, [run the governance gate](ENTERPRISE.md#enforce-the-release-policy) on the trusted query host. Each command evaluates its own inputs and has its own exit rules.

```sh
python3 -m depvoyage.impact_gate --db "$lab/db" "Allow partial order cancellation" \
  --conditions paid --conditions before_dispatch
```

The example exits 1 because the warehouse blocks this change. The gate exits 2 for unresolved or missing coverage and 0 when all reached endpoints have declared support without review flags. Parse errors hold the gate when they are in a service the change reaches. Add `--path orders/api.py` for each changed file, or `--strict` to hold on any parse error. Treat any execution error as a hold. Run against a current, complete and trusted operator index. Never expose privileged evidence or untrusted output in public CI logs. A passing policy check cannot guarantee that the proposed change is safe.

## Refresh independent deployment groups

For a directory of Git checkouts, use one database per group. Repeat `--checkout` for every required member. The command below reads a local deployment export.

```sh
python3 -m depvoyage.sync ./repos --db orders.sqlite --namespace staging --deployments deployments.json --checkout orders --checkout billing --wal --once
```

Only selected checkouts appear in this database. Each must have an unambiguous completed rollout and a locally available full commit. Without a selection, all checkouts still need pins. Avoid applying a selection to a database intended to cover all services.

On local storage, `--wal` allows concurrent readers. Sync waits up to 20 seconds for database locks. Failures preserve the previous snapshot and emit the last success, failure count and next retry delay. The delay doubles up to 64 times the interval, capped at the greater of 15 minutes and the configured interval. Success resets it and reports elapsed milliseconds. Alert on stale refreshes using [authenticated health](../GATEWAY.md#limit-tools-and-check-service-health).

Publish telemetry batches by atomic rename. Limit each input directory to 1,000 matching files and each export to 128 MiB. Rotate completed batches outside the watched directory. Age limits filter observations and do not remove files. Oversized or malformed batches abort the refresh.
