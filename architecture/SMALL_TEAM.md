# From one repository to a team of five to ten

**DepVoyage Teams** runs locally and is free under the [MIT license](../LICENSE). [Start with one checkout](#check-one-real-checkout) or [reuse a team configuration](#share-a-portable-workspace). For shared release decisions, [compare Teams and Enterprise](PRODUCTS.md).

```mermaid
flowchart LR
    A[Selected checkouts] --> B[Private SQLite index]
    B --> C[Local dashboard]
    B --> D[Agent via MCP]
    B --> E[Markdown review]
```

Start with a change whose callers you already know. For example, Orders calculates a price in `src/pricing.py`. Its HTTP handler in `api.py` returns that price to Cart and Support. The goal is to follow the same change locally and across all three repositories.

## Run the disposable example

From this source checkout, run the [workflow tests](../tests/test_team_workflow.py) on macOS or Linux with Git and uv installed.

```sh
uv run --no-project --python 3.13 --with-requirements requirements/identity.txt python -m unittest -v tests.test_team_workflow
```

The suite creates temporary Git repositories, builds private indexes, launches MCP over stdio and uses a temporary Unix socket. Ten synthetic identities use one OS account. Five see both callers and five can see only Cart. Each request must have a distinct audit identity. Without the optional identity dependencies the federated load test skips.

## Check one real checkout

[Install the latest DepVoyage release](../README.md#quick-start). [Team reviews require v0.10.4 or later](../CHANGELOG.md#release-compatibility). After upgrading an existing workspace, run one full refresh before selective refresh. Substitute your own directories and paths below.

```sh
depvoyage init ~/shop/orders --yes --client none
depvoyage doctor ~/shop/orders
depvoyage list_services --workspace orders
depvoyage impact_summary --workspace orders --path src/pricing.py
depvoyage python_impact --workspace orders src/pricing.py total
```

A managed Git checkout uses its folder name for the default service. Explicit service declarations, nested checkouts and detected modules can define separate services. Expect the local handler in `own_service_evidence`, which samples up to three citations. The `groups` field lists other affected services. Use `python_impact` for direct symbol references. Verify a citation in source, change a caller and run `depvoyage refresh --workspace orders`. Check that the result changes. Run doctor again after fixing any parse errors.

The commands deliberately leave client settings alone. To use an assistant, run [connect](../README.md#connect-a-coding-agent) for the desired workspace and ask the client to call `index_status`. A successful doctor probe verifies the local server. Client configuration and connection are separate checks.

## Add the other repositories

```sh
depvoyage init ~/shop --yes --only orders --only cart --only support --client none
depvoyage doctor ~/shop
depvoyage impact_summary --workspace shop --path orders/src/pricing.py
depvoyage refresh --workspace shop --repo cart
depvoyage web --workspace shop
```

The parent workspace has its own index. It does not inherit refreshes from the standalone Orders index. Check both caller names, CODEOWNERS and cited lines. Edit a route in Cart and refresh just Cart. Verify Support is unchanged. Use a full workspace refresh for checkout layout changes. Under **Services**, inspect the Orders map and impact coverage.

## Share a portable workspace

Save the following as `team.json` in a trusted location. Share only the checkout names and HTTP aliases. Each teammate chooses their own parent directory. No credentials, local paths or client settings belong in this file.

```json
{
  "repositories": ["orders", "cart", "support"],
  "hosts": {"orders.internal": "orders"}
}
```

```sh
depvoyage init ~/shop --team-config team.json --client none --yes
depvoyage doctor ~/shop
```

Every entry must be a distinct immediate Git checkout. The root's loose files stay outside the selection. The host map links calls such as `http://orders.internal/orders` to handlers in Orders. Use an empty object for no aliases. A conflicting declared host can leave the call unresolved. Refreshes reuse the saved settings and reject missing checkouts. Rerun the init command to apply changes to the JSON. A new explicit folder selection replaces the team settings.

When setup finds a linked producer and a caller in a different file, it prints a review command and caller line. Open the citation to check the dependency before relying on it.

## Review Git edits

A unique HTTP route moved within a service appears in `route_moves` with its original path, destination and new line. Local working, staged, pinned and managed comparisons check the service boundary, method and normalized path. Include both files when selecting Git edits. A renamed whole-segment parameter can preserve the route. Changed literal suffixes, constrained parameters, multiple matching handlers and cross-service moves can leave a removal for review. Verify the new handler and callers before relying on a move. Managed comparisons require an unrestricted local baseline with the original route identity. A refresh with older saved data can still report a possible removal.

Run `depvoyage review --workspace shop --repo orders --base main --explain` before refreshing to compare selected working files with a local branch tip. Use a full commit ID for a reproducible base. For a commit preview use `depvoyage review --workspace shop --staged --json`. Use `depvoyage worktrees list` for repository names. With multiple checkouts, select one for a custom base. Unborn branches require a first commit. Resolve conflicts and avoid symlinks.

Each side reparses up to 100 selected paths in a temporary copy without compiler enrichment. Remaining files come from the saved index and can differ from either revision. The comparison needs disk space for a copy. File reads are sequential, so pause concurrent edits. Check `before`, `changes`, `impact`, `deleted_paths` and `gaps` together. For a single checkout, look under **Within changed services** in the base section for earlier local caller citations. A deletion can appear as an unknown current path. Moves may look like a removal and addition. An empty selection reports only input metadata. No tests run and an advisory report can exit zero with gaps. Use branch comparison for two full revisions or Team review for non-Git folders.

## Draft a Team review

In a managed Git workspace choose **Before change** for HEAD, **Proposed change** for selected working files or **Compare changes** for both. These use the same temporary comparison as `depvoyage review --mode compare`. Other files come from the saved workspace. The default **Indexed draft** retains the citation editor and selected-file freshness checks. Use **Search all changes** to filter paths across Git pages. Under **Overview → Needs attention → Review guidance**, choose a project type for a shortcut and the default draft checklist in this tab. For example, **Event-driven** takes you to publishers and consumers. The selection leaves graph scope unchanged. Opening a trusted local file in VS Code or Cursor uses your installed URL handler. The separate [VS Code extension](../editors/vscode/README.md) can run a Git review from the editor.

When source is retained, review looks up the nearest indexed `package.json` and `pyproject.toml` for each selected file. It can suggest `npm test`, `npm run test:unit`, `npm run test:integration`, `python -m pytest` or `python -m tox`. Python configuration requires a TOML reader. Inspect the configuration and working directory before running anything. These are configuration hints. The tools never execute project scripts or verify runner availability.

For each visible policy, verify the endpoint, conditions and expiry. Unmapped routes, events and operations can offer a draft `implements` declaration. Replace the placeholder with a confirmed capability in a project `.depvoyage.jsonl` file, review the change and refresh. Suggestions are limited to 20 visible contracts and never modify files. A missing mapping may exist outside the current grants.

[Open Team review](https://linson007.github.io/depvoyage/dashboard.html?view=review) to inspect the Commerce example. The demo switcher lets you [follow the release](PRODUCTS.md#follow-one-commerce-release) into the Enterprise dashboard and portal. Draft editing and downloads are available locally.

When `init` finds a suitable handler or publisher, it prints a first review command. For the three-repository example, refresh the workspace after editing files and run either format.

```sh
depvoyage team-review --workspace shop orders/src/pricing.py
depvoyage team-review --workspace shop --json orders/src/pricing.py orders/api.py
```

In `depvoyage web --workspace shop`, open **Team review**. **Local Changes** groups staged, unstaged and untracked files by active Git checkout. Select up to 100 files and choose **Build review draft**. Use **Reload Git status** after editing or staging files. For a clean checkout or a change already committed, use **Add paths manually** or **Find indexed files**. **Files → Review this change** starts a draft from one file. Workspaces without local Git checkouts also accept pasted paths.

To build a change across views, choose **Add to review** beside files, declarations, comparison results, policy evidence, API entries, incident callers or search hits. Use **Review selected** to copy up to 100 paths into the draft form. The selection stays in the current tab for that workspace until you clear it or reload. Clearing the selection leaves paths already copied to the form intact. The sidebar restores recent list filters. Use **Reset** to start over.

In **Files**, choose **Local Git changes** for indexed paths only. Open **Team review** to see unindexed changes as well. **Go to line** in file review uses retained source. Follow the ownership citation to check the matching rule where available.

After a refresh, **Check previous callers** shows earlier route and publisher identifiers, owners and direct caller locations separately from current impact totals. Try `depvoyage team-review --workspace shop orders/api.py --json` after removing a publication. An unknown path can still have previous evidence. A parse failure alone produces no deletion claim.

Refresh once before the change. A managed refresh examines up to 500 prior route and publication facts from changed files and retains up to 500 affected paths. Each report shows at most 20 missing contracts and 20 direct callers per contract. No-op refreshes preserve this information. Another edit to the same path replaces it. Reconfiguration, changed scope, a different active checkout or a parser rebuild can clear it. A moved endpoint can look like a removal. Compare the relevant Git revisions for a complete comparison of indexed changes. Historical details are unavailable to scoped readers and published graphs.

The file list comes from read-only local `git status`. The report starts from those paths in the last indexed snapshot. DepVoyage follows dependency links, looks up owners and ranks test candidates, then formats the results as Markdown. This works without an LLM or an API key. **Who to involve** shows the owners and source citations for potentially affected services. Refresh the workspace to bring new files and edits into the analysis. A deleted file can still point to evidence in the previous index. Use **Compare branches** for a committed base/head comparison.

The private dashboard and `depvoyage team-review --workspace shop orders/api.py` check the selected indexed files against disk when building a draft. A file can be changed in Git and still match the index. Modified, missing and unreadable files trigger warnings in the summary and Markdown. Select **Reindex and rebuild draft** to refresh the whole workspace. Deleted paths may then disappear from the index. Keep the old draft if you need that evidence. The CLI can refresh with `depvoyage refresh --workspace shop`. Other files, shared and standalone indexes, MCP queries and `--allow` reads receive no disk check. Look for `impact.analysis.working_tree` in JSON and the index time in Markdown. A match checks the selected file contents only. An unparsed file elsewhere can hide a subscriber and now appears in review gaps.

Check **Indexed file versions** for each checkout's capture time, branch, commit and file digest. Commit IDs describe the checkout at indexing time and can exclude uncommitted edits. Include these details in Markdown only when appropriate for the audience. Check skipped inputs and unresolved calls, choose **Edit draft**, and append a verification checklist or question for owners. **Copy Markdown** and **Download Markdown** use the current text.

### Compare saved reviews

Changing the file selection marks the displayed draft as covering the previous selection. A failed build leaves that draft available. When a successful rebuild would replace unsaved edits, the dashboard asks first. Download the draft or choose **Save in this browser** to keep up to five private drafts per workspace at this dashboard origin. Under **Review history**, select **Earlier save** and **Later save**, then choose **Compare saved reviews**.

The comparison covers paths, components, owners, tests, commands, contracts, policy evidence, citations, coverage and revisions. Inspect the saved Markdown side by side. Use **Reopen saved Markdown** to edit historical text.

Saving stores these private details in browser storage even when you edit the draft text. Clear saved reviews before sharing a browser profile. Older saves support only paths, components and text. Comparisons cover captured results and can omit sampled evidence. They cannot reconstruct either full graph. Saved text can be stale. Rebuild before relying on it. **Clear saved reviews** erases this browser history. Shared and public views cannot save drafts. In the Commerce demo, choose a sample file set and use **Preview draft**.

### Verify and edit the draft

Look for the handler in Orders and caller citations in Cart and Support. Verify field use in source before requesting a migration. Suggested tests are candidates. Run them separately. Inspect unknown paths, missing owners and unresolved calls even if traversal finished. The review only covers the selected index. A checkout omitted at setup can be invisible. Keep drafts private until you have checked the audience.

Check the four counts at the top of the summary. Local citations show a sample of evidence within the changed services. When no other service appears, **Reviewed files and same-service evidence** opens automatically. Check whether other checkouts were omitted. Review flags count distinct issues reported by the analysis, including unknown paths and removed contracts.

Expand **Choose citations and tests**, deselect irrelevant entries and choose **Regenerate from selection**. Coverage warnings and previous contracts stay in the draft. **Undo regeneration** restores the previous draft and its selection once. Leaving the review loses this history. Inspect the result before sharing. If your organization operates a shared portal, [compare the release baseline locally](ENTERPRISE.md#compare-a-local-change-with-the-shared-graph).

## Choose how teammates read the graph

- **Individual development** — Each developer runs the same folder selection against their own checkouts. Uncommitted edits stay local. Compare branch and commit selections with `depvoyage worktrees list --workspace shop` when results differ.
- **One shared host** — An operator indexes trusted checkouts under a dedicated account and runs the [gateway](../GATEWAY.md) with folder grants. The operator can identify the managed SQLite path from `depvoyage connect --workspace shop --print`. Give teammates the gateway relay configuration only. The direct MCP command and private dashboard have full index access, including searchable source. Use [signed identities](IDENTITY.md) if multiple readers share one OS account.

Before relying on the results, repeat a known change for each access group and check ownership, stale links, audit records and revocation. A restricted reader can get an empty result even when another team depends on the change. Treat impact as review assistance.
