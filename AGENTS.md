# Working on DepVoyage

These instructions apply to every change in this repository. Read [CONTRIBUTING.md](CONTRIBUTING.md) for the full commands and release process.

## Before editing

- Inspect the working tree and relevant code, docs and tests. Preserve unrelated edits. Use synthetic fixtures and keep private workspaces, credentials and local settings out of public output.
- Identify the affected user workflows across CLI, MCP, dashboard, shared deployments and the public site. Check whether saved indexes, permissions, migration instructions or optional dependencies change.

## Keep documentation and the site current

- Update affected guides in the same change. Check the README, agent setup prompt, changelog, gateway and security instructions, and relevant architecture guides. Include runnable examples, limitations and any upgrade steps. Record substantive changes in the changelog.
- Review the homepage, navigation, search, comparison copy and generated reference for stale claims. Edit source files, never `site/dist`. The site builds guides and MCP schemas from the checkout.
- For dashboard changes, verify both the private dashboard and public Commerce demo. Share the UI in `depvoyage/web.*`. Update `scripts/dashboard_demo.py`, `site/preview.js`, `site/preview.css` and browser checks as needed. Cover new public views and controls. Document any local-only view in `site/check.cjs` with its reason. Use only the disposable Commerce sample and keep the public demo free of server calls, private paths and mutation actions.
- Refresh affected tracked screenshots with the commands in CONTRIBUTING.md and inspect desktop and mobile layouts. Check homepage shortcuts and source citations. Pages also refreshes its screenshots during CI.

## Verify and release

- Run focused regression tests, `python3 -m scripts.check_docs`, `python3 -m unittest scripts.test_automation`, `npm run build --prefix site` and `git diff --check`. For application or site changes, run the private dashboard and site browser checks. Report failures and skipped checks.
- Before each new commit run `python3 scripts/release.py --next` from a full checkout. Include the updated package version and Helm appVersion. Use `--stamp` for the current commit when amending. Never increment the index format or chart version merely to match the package.
- Check the staged diff with `python3 -m scripts.check_changes`. For an internal change with no documentation impact, pass `--reason "specific explanation"` and include that explanation in a `Docs-impact: ...` commit trailer. Preserve it when squashing.
- A push to main triggers public PyPI releases for new first-parent commits, including documentation commits. Push only when requested. Never force-push main, move release tags, bypass checks or upload from a local dist directory. After a requested push, verify the Tests, Pages and PyPI outcomes and report any pending or failed steps.
