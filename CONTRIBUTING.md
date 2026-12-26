# Contributing to DepVoyage

Use synthetic repositories and redacted examples. Report sensitive issues through the [private reporting process](SECURITY.md).

## Find the code

| Directory | Responsibility |
| --- | --- |
| [depvoyage](depvoyage) | CLI, indexing, analysis, MCP tools, gateway and synchronization |
| [depvoyage/compiler](depvoyage/compiler) and [depvoyage/providers](depvoyage/providers) | Optional language helpers and external graph integrations |
| [tests](tests) | Unit and integration tests with shared fixtures in support.py |
| [benchmarks](benchmarks) | Reproducible workloads and incident cases |
| [example](example), [demo](demo) and [examples](examples) | Minimal Python workspace, multilingual workspace and import samples |
| [architecture](architecture) | Product walkthrough, design decisions and operational limits |
| [scripts](scripts) and [requirements](requirements) | Release checks and optional dependencies |

## Run locally

From the repository root, run the core suite with Python 3.9+ and SQLite. CI runs the core suite on Python 3.9 on Linux and the expanded suite on Python 3.13 on Linux and macOS.

```sh
python3 -m unittest discover -v
python3 -m unittest tests.test_gateway -v
python3 -m scripts.check_docs
```

Use Python 3.13 for the expanded suite. Node with npm, Go and a JDK enable compiler checks. Look at the skipped tests to see which integrations ran.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[languages,http,regex,scip]'
npm ci --prefix depvoyage/compiler --ignore-scripts --no-audit --no-fund
python -m unittest discover -v
python -m benchmarks.benchmark_incidents
```

The [compiler regression appendix](architecture/REGRESSIONS.md) records source cases and refresh coverage.

See the [compiler](architecture/COMPILER.md), [semantic search](architecture/DISCOVERY.md) and [provider](architecture/PROVIDERS.md) guides for optional setup.

## Submit a change

Include a focused regression test and explain how to reproduce the issue. For extraction changes, include both an expected relationship and a similar case that should stay unrelated. Check incremental indexing against a fresh index and review the index format version when changing stored data. For MCP changes, update the README tool table and test restricted access.

Run `git diff --check` before submitting. Include the commands you ran and any skipped integrations in your pull request. Keep databases, credentials, private source and local agent settings out of commits.

## Before each commit

Use a full Git checkout. Read [AGENTS.md](AGENTS.md) for the repository checklist. Run `python3 scripts/release.py --next` and stage the updated `depvoyage/__init__.py` and `deploy/helm/depvoyage/Chart.yaml` with your changes. Repeating the command before committing yields the same version. Use `--stamp` to prepare the current commit for a build. Run `python3 -m unittest scripts.test_automation` to test the checks without uploading anything.

Run `python3 -m scripts.check_changes` against staged files. CI compares the PR or main push with its base. Application, deployment and packaging changes require a guide or changelog update, or a reason in the commit message. For example, preview an internal refactor with `python3 -m scripts.check_changes --reason "Refactors internal helpers without changing output"`. Add a blank line after the commit summary and include the following trailer.

```text
Docs-impact: Refactors internal helpers without changing output
```

Preserve that trailer on squash merges. The check flags missing review evidence. Reviewers still need to confirm that examples and claims match behavior.

## Check a release

In a clean checkout with the virtual environment active, build the source distribution and wheel, then check the archive contents and smoke-test the wheel in an isolated environment. CI also runs the core suite from the extracted source distribution.

```sh
python -m pip install build
python -m build
python scripts/check_dist.py
```

Keep the fixture list in MANIFEST.in current when adding sample files. Review the [release and rollout checks](architecture/READINESS.md) before deploying.

## Publish documentation

The [project site](https://linson007.github.io/depvoyage/) is built from this checkout. Edit the README, gateway, security or contributing guide, or any top-level Markdown file in [architecture](architecture). Stage new architecture guides and screenshots before building. The site discovers them with `git ls-files`. Add an entry to `groups` in [the site builder](site/build.mjs) for a specific navigation section. The guide outline uses level-two headings. Each guide’s **View source** link points to the commit used to build the site.

The MCP reference uses the full registry, focused and compact profiles and argument schemas from [graph.py](depvoyage/graph.py). Include every input name in the README table. The documentation check compares its Inputs column with the registry. Site search indexes guide headings, selected demo tasks, MCP arguments and flags from fenced shell examples. Search for a flag such as `--gate-on` or combine a tool name with a field, such as `impact_summary --expected_generation`. Keep the notes on argument combinations in `site/build.mjs` aligned with runtime validation.

The site renders the [VS Code guide](editors/vscode/README.md) and [agent setup prompt](setup.md) as HTML. It also copies `setup.md` verbatim for agents. Use absolute project site URLs for links from the raw prompt to other guides. Run `node --test editors/vscode/extension.test.js` for the editor commands. The browser suite checks the command titles against the extension manifest.

The [Enterprise dashboard](https://linson007.github.io/depvoyage/enterprise-dashboard.html) and [review portal](https://linson007.github.io/depvoyage/review-portal.html) share one synthetic release. Keep `site/portal-preview.js` read-only and cover all portal tabs in `site/check.cjs`. The build removes the login form and blocks network calls inside the sample frames.

The [public dashboard](https://linson007.github.io/depvoyage/dashboard.html) reuses the local dashboard HTML, CSS and JavaScript. [The build script](scripts/dashboard_demo.py) creates a disposable Commerce workspace and exports sample query results. Keep the [browser adapter](site/preview.js) and [site checks](site/check.cjs) aligned with changes to the dashboard. Never substitute a developer workspace for the public sample.

For every major feature, operational change or migration, add a dated section at the top of [project updates](CHANGELOG.md). Link to the affected guides and include any required upgrade steps. The newest heading appears on the homepage. Use a single H1 per guide and relative Markdown links. Put public screenshots under `architecture/` and reference them from a guide.

With Node 24 or newer, npm and Python 3.13, run these commands from the repository root.

```sh
python3 -m scripts.check_docs
npm ci --prefix site --ignore-scripts
npm run build --prefix site
python3 -m http.server 8000 --directory site/dist --bind 127.0.0.1
```

Open [the local preview](http://127.0.0.1:8000/). With Chrome installed and the preview running, use `npm run check --prefix site` in another terminal to check the layout, navigation, search and diagrams. The Pages workflow checks pull requests and runs inside Tests on pushes to `main`. It regenerates the Commerce screenshots in its disposable checkout before publishing the site. The browser tests compare the public navigation against the local view registry and explicit local-only exceptions. You can rerun the Pages workflow manually on `main`. Build output and local databases stay out of Git.

## Dashboard and release checks

Run `npm ci --prefix site --ignore-scripts` and `node site/check-dashboard.cjs` with Chrome installed. Set `PYTHON` to an absolute interpreter path to test a specific environment. The check creates and removes its own temporary workspace.

With the identity extra installed, run `node site/check-portal.cjs` to exercise the authenticated shared review UI against disposable identities and an in-memory ASGI fixture. The public demo reuses the portal UI with read-only sample responses. It has no authenticated backend.

To refresh the tracked screenshots, use the bundled disposable Commerce sample. The dashboard, API and events catalog, file review and architecture map show the local dashboard, including local-only navigation. The change review shows the offline HTML report generated from the same synthetic workflow. Inspect the images before committing them, then rebuild the site.

```sh
PREVIEW=architecture/dashboard.png \
FILE_PREVIEW=architecture/file-review.png \
MAP_PREVIEW=architecture/architecture-map.png \
CHANGE_PREVIEW=architecture/change-review.png \
API_PREVIEW=architecture/api-events.png \
node site/check-dashboard.cjs
```

To reproduce the additional call-site sample, install `h11==0.16.0` and `packaging==26.4` in a disposable environment and run `python -m benchmarks.benchmark_fresh_sites`. The first run found 9 of 10 manually labeled calls and 0 of 10 named distractors. The existing function-call scorer missed the SpecifierSet constructor at packaging/requirements.py line 153. These are selected sites in installed distributions outside the earlier benchmark set. They do not establish repository-wide precision or recall.

## Expanded CI checks

The Python 3.13 integration jobs install a hash-checked lock. When a language, identity, HTTP, regex or SCIP requirement changes, run the `uv pip compile` command in the header of `requirements/ci.lock` and commit the refreshed lock with the update. CI checks the expanded suite against an 80% line coverage floor. The package job runs targeted mypy checks on manifest, artifact, deployment and Git readers, impact, relation policies, evidence, review services and CI delivery. Run `ruff format --check depvoyage` across the package and `python3 -m benchmarks.benchmark_release` for the review performance checks. Follow the [pinned formatting checks](.github/workflows/test.yml) and run `python3 -m unittest tests.test_review_reliability` plus the [review benchmarks](architecture/READINESS.md#measure-the-review-workflow) when changing those paths. Weekly dependency audits cover that integration lock and both npm lockfiles.

Run `python3 -m benchmarks.benchmark_abstention` to check ambiguous package imports and same-path HTTP routes across 100 generated services. The four-label policy benchmark keeps expired policies in its original unknown category. Query results report expiration separately.

## Maintain the 1.x interface

Run `python3 -m unittest tests.test_v1_contract` for registry and local review changes. Preserve the 1.0.0 input baseline in `tests/mcp-v1.json` through the series. Add separate regression tests for new arguments. When a check detects an incompatible change, restore compatibility or plan a major migration. Review the [upgrade and rollback procedure](architecture/READINESS.md#upgrade-and-rollback) and verify the installed CLI and compact MCP results with `scripts/check_dist.py`.

## Publish to PyPI

**Every push to main can publish public stable packages.** Use branches for work in progress. Squash before merging if you want one release per feature. A merge commit on main counts once. A fast-forward push containing several commits assigns a release to each new first-parent commit, including documentation-only changes.

1. [The version script](scripts/release.py) counts first-parent commits following the release anchor. The first commit in a new series uses patch zero. CI recalculates the package and Helm app versions in the build checkout so merges and concurrent branches cannot reuse a number. A failed build can leave a gap. Preserve main history. For a new minor series, change the series and reset the anchor to the verified previous main tip in the dedicated release commit. Push each series separately and verify its release before changing the anchor again.
2. [Tests](.github/workflows/test.yml) gates release dispatch on the push tip's Python matrix, package checks and Pages deployment. It creates lightweight version tags and dispatches [the publisher](.github/workflows/publish.yml) on each tag. An existing tag must already point to the expected commit.
3. Each tag must match its position on main. The publisher reruns core tests, the docs and dashboard checks, builds the wheel and source distribution and smoke-tests the installed wheel. Only the isolated upload job receives PyPI identity permissions. Separate releases may finish out of order.
4. Keep the PyPI trusted publisher configured for `linson007/depvoyage`, workflow `publish.yml`, environment `pypi`. Restrict that environment to version tags. GitHub Actions needs permission to create tags and dispatch workflows. Keep writes to main and version tags restricted to trusted maintainers.

Check the release workflow for each tag and verify the version on [PyPI](https://pypi.org/project/depvoyage/). A green Tests run confirms dispatch, while publication has its own result. Retry an interrupted upload by rerunning the failed job with its verified artifacts. If a tag exists but dispatch failed, manually run **Publish DepVoyage to PyPI** on that tag. Never move tags or reuse published versions. Correct a bad release with a new commit.
