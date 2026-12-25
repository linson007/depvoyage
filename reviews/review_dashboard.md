# Dashboard review — Team review and workflow pages

Remaining suggestions from the 26 December 2026 review. Keep changes focused on helping a small team verify what could break, who owns it and where the evidence is incomplete. Use synthetic workspaces for testing and keep the public Commerce sample read-only.

## Team review

- Support sorting and filtering across all pages of Git changes. Add facets and pagination to the indexed-file picker for non-Git workspaces.
- Replace Markdown pattern matching with structured citation selection. Offer an original-to-edited diff, private save and resume, and runnable test commands where the project declares them.

## Compare branches

- Support related changes across multiple repositories, parent and base presets, line-by-line diffs, cancellable progress and a bounded cache for pinned source lookups.
- Allow explicitly configured compatibility checks with detailed failure reasons. Keep external tools and network checks opt-in.

## Impact analysis

- Add an indexed-file picker with path autocomplete and a capability browser for large manifests. Show provider confidence, omitted evidence counts and direct actions for individual checklist items.

## API & events

- Join handlers, callers, request and response fields, schema requirements, AsyncAPI payloads and compatibility evidence in one operation view.
- Add ambiguity and verification filters, category coverage counts, multi-repository selection, sorting and explicit cluster and environment selectors. Evaluate tables and webhooks where supported.

## Incidents

- Add a graphical waterfall, configurable context window and time-range search beyond the latest 100 traces. Show telemetry import status by environment and service, with validation commands.

## Code search

- Add named searches and shareable filters with privacy safeguards. Show enclosing symbols, ranking explanations, and a find-in-file action. Explore semantic search on suitably configured indexes and separate provider and telemetry searches.

## Workspaces

- Add a folder picker, scope editor, team configuration import and module and language breakdown before indexing.
- Support rename, search, sorting, private backup and separately confirmed index cleanup. Show dirty status before switching worktrees and per-checkout refresh failures.

## Hub & freshness

- Support operator-defined sync age thresholds, sorting, pagination and retained filters across reloads. Add per-repository publication, shard and rejection details with recovery actions.

## Integrations

- Show provider history and sample changes. Explore private backup and undo without retaining superseded private evidence by default.
- Add client-specific MCP setup and connection verification. Link directly to provider-filtered analysis and document additional import formats as they become supported.

## Cross-domain validation

- Test representative tasks in a monolith, library monorepo, data pipeline, non-Git folder and mixed-language workspace. Measure time to verify impact and cases where missing evidence is mistaken for safety. Use results to prioritize additional importers, ecosystems and shareable views.
