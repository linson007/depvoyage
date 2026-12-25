# Small-team usability review

**Historical snapshot · 25 December 2026.** [DepVoyage review source and evidence at commit 27516b2](https://github.com/linson007/depvoyage/blob/27516b2/architecture/USER_WORKFLOWS.md).

This review covers a developer working in one checkout and a team of five to ten sharing a few repositories. The DepVoyage evidence comes from the local working tree, including unreleased changes. The comparison uses the [Repowise local dashboard guide](https://github.com/repowise-dev/repowise/blob/main/docs/start/DASHBOARD.md) and [agent documentation](https://github.com/repowise-dev/repowise#readme). Repowise was not installed or timed. Hosted-only functionality is outside this comparison.

**Decision.** Start a guided usability pilot for file impact and ownership. Dashboard breadth alone cannot establish which tool makes review easier. DepVoyage has a concrete workflow worth evaluating where a business requirement crosses service boundaries and partner constraints. The [five-repository exercise](../README.md#what-the-five-repository-demo-measured) scores imported evidence within DepVoyage. It cannot establish a winner between products.

## Walkthrough by user

| User and task | Gap found | Available in this checkout | Remaining friction |
| --- | --- | --- | --- |
| New dashboard user onboarding several checkouts | Adding a parent directory could include loose documents | Git checkouts only, saved selection protection and scope persistence across CLI refresh | Selecting a fixed subset and previewing exclusions still require the CLI. A full refresh in Git-only mode adds new immediate checkouts. |
| Developer tracking a specific change | The file count led to workspace administration. Search stopped at a snippet. | Overview, search and service citations open a file review with owner, impact, digest-checked preview, recorded history and copy actions | Source is a preview. Symbols and call evidence support back navigation within a dialog. Direct editor jumps remain unavailable. |
| Reviewer coordinating a PR | A requirement prompt could not express an exact file set | Paste up to 100 indexed paths. Deduplicated impact separates changed owners from downstream teams and flags unknown paths. | Branch comparison opens pinned excerpts on either side. Starting a draft transfers paths to the active index and checks selected working files. Suggested reviewers come from ownership rules. It does not fetch hosted PRs or rank individual contributors. |
| CLI agent discovering paths | A missing database error could send an initialized user back to standalone indexing | Workspace guidance, command descriptions, list_files, repeated --paths and a copyable command tied to the dashboard index | Managed reads still require explicit --workspace. Required arguments are positional and options use flags. Errors are primarily text. |
| MCP agent working under grants | No browsable inventory for paths without edges. Scope can hide callers. | list_files returns permitted paths, owners, availability and digests. impact_summary covers changed paths. Source retrieval requires a visible digest or revision. | The default offers 36 tools. Local stdio supports 10 with `--compact`. Ordinary scoped results cannot establish organization-wide safety. |
| Team lead deciding where to focus | Aggregate coverage numbers did not explain which files to inspect | Parse errors and unresolved targets lead to filtered lists. Services surface missing owners. | The review queue includes maintenance findings and a Git activity ranking. A commit count cannot predict failures. Test discovery cannot measure coverage. |

[View the local dashboard’s Commerce file review](file-review.png) or [open the public Commerce demo](https://linson007.github.io/depvoyage/dashboard.html). The private dashboard can read the entire selected index. Never share its URL or direct database command as a team access mechanism. Use the [gateway](../GATEWAY.md) for scoped agents.

## How the products compare

| Task | Assessment |
| --- | --- |
| Learn an unfamiliar repository | Repowise documents browsable symbols, architectural communities, Git contributors, decisions and documentation. DepVoyage provides symbols, connected groups, folder links, a service map, generated Markdown, indexed files and source search. Overview draws up to ten links. Dependency graph draws up to 20 from each 200-link page. Use the evidence list and filters to inspect the rest. |
| Prioritize maintenance | Repowise documents code health, tests, dead code and refactoring views. DepVoyage flags 60-line functions or 10 control blocks, duplicate source files containing a function of at least five lines, and private Python helpers with no indexed caller. Do not use parse success as a quality score. |
| Review impact | Both cover dependencies across repositories. DepVoyage exposes file-set impact and citations across three interfaces. Repowise documents additional test and reviewer context. Compare on identical labeled changes before making accuracy claims. |
| Investigate a business rule | DepVoyage can connect a proposed partial order cancellation to an explicit warehouse restriction, separate unverified partner calls and reconcile incident evidence. This is a product focus. A competitive advantage remains unmeasured. |
| Start an agent session | Repowise documents a compact default tool set for several clients. DepVoyage offers an opt-in compact stdio configuration and retains the full default for compatibility. Measure tool selection errors, payload size and turns to first correct citation. |

## Reviewer walkthrough

1. Open Repository health and inspect the first parse error or unresolved link. Check the corresponding source. Open Git activity and distinguish frequently changed files from confirmed problems.
2. In the commerce demo, find `cancel_order` in Symbols. Follow the caller to `orders/tests/test_cancel.py`. Return to the declaration and check the suggestion in file review.
3. Open Architecture. Select Shipping and follow the event back to Orders. Copy the onboarding guide and verify a contract against a file and line.
4. In a local checkout, compare a branch that removes a route with its base. Check the base-side evidence, reviewer list and missing checks. Verify that the active workspace stays unchanged.
5. Repeat with the CLI and a local compact MCP session. Compare the visible declarations and cited links. The dashboard can copy a whole guide while MCP returns pages. Use full mode for specialist tools. See [review commands](../README.md#review-a-repository-or-a-small-workspace) and [compact stdio regression](../tests/test_team_workflow.py#L143).

## Before observing users

1. **Dashboard developer.** Start the commerce demo. Ask who depends on orders/api.py, which teams own those callers and where the event is consumed. Expect Shipping and Warehouse, two owners and a cited line in each. Open one citation. Repeat from Code search.
2. **Reviewer.** Paste orders/api.py twice and a missing file. Expect two other services and an incomplete warning. A reviewer who interprets this as approval has identified a UX failure.
3. **CLI and MCP.** On the same snapshot and grants use index_status, list_files, impact_summary and file_at. Compare paths, owners, totals, line numbers and digests. Edit a source and refresh. Reject the old citation. The copied CLI command reruns a live query and does not pin the snapshot.
4. **Access boundaries.** Give one reader just Orders and Cart and another all three repositories in the [team fixture](../tests/test_team_workflow.py). Cart should be the restricted reader’s only downstream service. A request naming a hidden path must behave like one naming an absent path. A user must never learn about hidden files from totals or suggestions.
5. **On-call developer.** Ask whether the warehouse timeout proves a production cause. Expect the user to identify the staging environment and distinguish observed calls from inferred paths.

Run the [small-team tests](SMALL_TEAM.md) and the browser check in [site/check-dashboard.cjs](../site/check-dashboard.cjs). The browser test needs Chrome and the site's development dependencies. Automated checks cover navigation, file filtering, mobile width, evidence, unknown paths, search and the existing dashboard flows. They do not measure human comprehension.

## A fair product trial

Use the same frozen repositories, commits, permissions and provider settings. First run both tools without optional models, then evaluate opt-in features separately. Ask owners to label expected callers, tests, unknowns and evidence before showing predictions. Include a deleted endpoint, duplicate service names, a dynamic call and an unrelated change. Alternate product order across participants. Record setup time, task success without coaching, time to a verified citation, missed and incorrect callers, false assurances, agent requests and tokens. Report raw counts by task and avoid broad conclusions from a small sample.

Use the [self-hosted CI example](../examples/ci/pull-request-impact.yml) to test PR comments with `depvoyage-pr --post`. Prioritize the next iteration by observed failures. A user overlooking incomplete coverage or indexing the wrong folder takes precedence over cosmetic issues. Prioritize hosted PR metadata and Checks integration, contributor history or deeper maintainability analysis only after measuring where the local workflow falls short.
