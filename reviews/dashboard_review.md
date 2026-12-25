# Dashboard page-content review

Remaining suggestions for the private Teams dashboard. Keep the public Commerce tour read-only and use synthetic examples for validation.

## Goal lenses

1. **Change impact before editing.** The project goal is to answer “what could this change break?”: trace dependencies across repositories and APIs, flag business rules, identify affected teams and show evidence for every finding.
2. **Human companion to MCP.** The dashboard should let a developer start from a real change, verify callers/owners/rules in source, and turn findings into a review or PR draft. Inventory browsing is supporting material, not the end product.
3. **Small team, mixed domains.** A team of five to ten may run a monolith, a monorepo, a few services, a library/SDK, a data pipeline, mobile apps or infrastructure. They may use any language, have no OpenAPI/Kafka/telemetry, no `CODEOWNERS`, no Git history in some folders, and different vocabulary for “service”, “module” and “package”.
4. **Honest evidence.** Results are candidate static evidence. The UI should distinguish “no link found” from “cannot see / not parsed / not compiled / ambiguous / truncated”.
5. **Repeatable workflow.** A user should move from a question to affected components, owners, tests and a shareable draft without needing to know CLI flags or internal graph node names.

## Remaining page suggestions

### Overview

- Distinguish missing optional parsers from unsupported extensions with specific setup or import guidance for each format. Distinguish known stale publications from local edits since indexing.

### Repository health

- Compare service-level signals across snapshots. Include the exact indexed branch, date range and shallow-clone status where available, and support branch filtering.
- Extend configurable checks beyond function thresholds. Add confidence and severity for individual findings, large-file checks and language-specific unreferenced-code checks with false-positive fixtures.
- Distinguish absence of nearby tests from absence of any tests in a service. Show direct dependents alongside findings where supported.

### Symbols

- Add visibility, export information, containing scopes, aliases and recent symbols. Improve fuzzy matching and candidate disambiguation for overloads with identical short names.
- Separate distinct callers and callees from call-site counts and show which parser or provider covered the declaration.

### Architecture

- Add workspace profiles, configurable terminology, module boundaries and descriptions for libraries, pipelines, monoliths and infrastructure projects.
- Include shared-contract summaries, busiest flows and external systems at each level. Support following a multi-hop path without switching to the raw graph.
- Add project-specific checks and an ordered reading path based on actual entry points to the onboarding guide.

### Files

- Add generated-file detection, last-commit filtering, directory breadcrumbs and selection across multiple folders.
- Compare working content against indexed digests where authorized. Add in-file find, opt-in editor links and per-row dependent counts.

### Services

- Add per-service contract, package drift, incoming and outgoing counts, publication age and fan-in or fan-out sorting.
- Extend service metadata with domain, criticality, display names and multiple owner roles. Evaluate additional owner sources and a registry editor that preserves explicit operator control.

### Packages

- Expand indexed ecosystems, manifest groups and workspace protocols. Keep development and optional dependencies distinct from runtime edges.
- Associate lockfile entries with specific manifests and transitive paths, normalize equivalent ranges and distinguish unpinned requirements from unsupported syntax.
- Add version-aware offline advisory and license analysis, dependency paths, upgrade-specific test selection and complete CycloneDX or SPDX export. A package name match alone cannot establish a vulnerability.

### Dependency graph

- Filter by source and destination component independently, evidence provider, ambiguity and confidence. Add a working-tree overlay and inline component aggregation with expand and collapse.
- Extend endpoint search beyond the current page, highlight alternative paths and explain cycles in context. Improve large graph layout and keyboard exploration.
- Add full filtered exports in Mermaid or DOT and reusable named views.

## Across views and validation

- Evaluate gateway-scoped, read-only sharing and reproducible filter snapshots. Keep private launch credentials, source queries and local paths out of URLs. Add redacted summaries and CSV exports.
- Extend supported imports for non-native ecosystems, including SARIF and additional provider formats. Distinguish imported evidence from native analysis.
- Check empty, zero and truncated states across optional integrations and large workspaces. Give precise next steps where coverage remains unknown.
- Run task-based usability sessions on a library monorepo, data pipeline, monolith, non-Git folder and mixed-language repositories. Measure time to verified impact and record cases where users mistake missing evidence for safety.
