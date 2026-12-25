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

See the [compiler](architecture/COMPILER.md), [semantic search](architecture/DISCOVERY.md) and [provider](architecture/PROVIDERS.md) guides for optional setup.

## Submit a change

Include a focused regression test and explain how to reproduce the issue. For extraction changes, include both an expected relationship and a similar case that should stay unrelated. Check incremental indexing against a fresh index and review the index format version when changing stored data. For MCP changes, update the README tool table and test restricted access.

Run `git diff --check` before submitting. Include the commands you ran and any skipped integrations in your pull request. Keep databases, credentials, private source and local agent settings out of commits.

## Check a release

In a clean checkout with the virtual environment active, build the wheel from the source archive and run an isolated installation check.

```sh
python -m pip install build
python -m build
python scripts/check_dist.py
```

Keep the fixture list in MANIFEST.in current when adding sample files. Review the [release and rollout checks](architecture/READINESS.md) before deploying.

## Publish documentation

The [project site](https://linson007.github.io/depvoyage/) is built from this checkout. Edit the README, gateway, security or contributing guide, or any top-level Markdown file in [architecture](architecture). Stage new architecture guides and screenshots before building. The site discovers them with `git ls-files`. Add an entry to `groups` in [the site builder](site/build.mjs) for a specific navigation section. The MCP reference uses the full registry, compact subset and argument schemas from [graph.py](depvoyage/graph.py). The [agent setup prompt](setup.md) is copied verbatim.

The [public dashboard](https://linson007.github.io/depvoyage/dashboard.html) reuses the local dashboard HTML, CSS and JavaScript. [The build script](scripts/dashboard_demo.py) creates a disposable Commerce workspace and exports sample query results. Keep the [browser adapter](site/preview.js) and [site checks](site/check.cjs) aligned with changes to the dashboard. Never substitute a developer workspace for the public sample.

For every major feature, operational change or migration, add a dated section at the top of [project updates](CHANGELOG.md). Link to the affected guides and include any required upgrade steps. The newest heading appears on the homepage. Use a single H1 per guide and relative Markdown links. Put public screenshots under `architecture/` and reference them from a guide.

With Node 24 or newer, npm and Python 3.13, run these commands from the repository root.

```sh
python3 -m scripts.check_docs
npm ci --prefix site --ignore-scripts
npm run build --prefix site
python3 -m http.server 8000 --directory site/dist --bind 127.0.0.1
```

Open [the local preview](http://127.0.0.1:8000/). With Chrome installed and the preview running, use `npm run check --prefix site` in another terminal to check the layout, navigation, search and diagrams. The Pages workflow builds and checks pull requests. A push to `main` publishes the generated files through GitHub Pages. You can rerun the Pages workflow manually on `main`. Build output and local databases stay out of Git.

## Dashboard and release checks

Run `npm ci --prefix site --ignore-scripts` and `node site/check-dashboard.cjs` with Chrome installed. Set `PYTHON` to an absolute interpreter path to test a specific environment. The check creates and removes its own temporary workspace.

To refresh the public screenshots, use the built-in Commerce demo. Inspect the images before committing them, then rebuild the site.

```sh
PREVIEW=architecture/dashboard.png \
FILE_PREVIEW=architecture/file-review.png \
MAP_PREVIEW=architecture/architecture-map.png \
node site/check-dashboard.cjs
```

To reproduce the additional call-site sample, install `h11==0.16.0` and `packaging==26.4` in a disposable environment and run `python -m benchmarks.benchmark_fresh_sites`. The first run found 9 of 10 manually labeled calls and 0 of 10 named distractors. The existing function-call scorer missed the SpecifierSet constructor at packaging/requirements.py line 153. These are selected sites in installed distributions outside the earlier benchmark set. They do not establish repository-wide precision or recall.

For a release, update the package version and changelog, build from a clean commit and run `python scripts/check_dist.py`. Create an annotated tag matching `v` plus the package version on the tested commit. CI checks the tag against the installed version string. A tag alone does not publish the package.

## Expanded CI checks

The Python 3.13 integration jobs install a hash-checked lock. When a language, identity, HTTP, regex or SCIP requirement changes, run the `uv pip compile` command in the header of `requirements/ci.lock` and commit the refreshed lock with the update. CI checks the expanded suite against an 80% line coverage floor. The package job runs targeted mypy checks on manifest, artifact, deployment and Git readers. Weekly dependency audits cover that integration lock and both npm lockfiles.

Run `python3 -m benchmarks.benchmark_abstention` to check ambiguous package imports and same-path HTTP routes across 100 generated services. The four-label policy benchmark keeps expired policies in its original unknown category. Query results report expiration separately.

## Publish to PyPI

Configure the PyPI trusted publisher for project `depvoyage`, owner `linson007`, repository `depvoyage`, workflow `publish.yml` and environment `pypi`. For the first release use a pending publisher. Protect that GitHub environment with release reviewers and restrict deployments to reviewed version tags.

After the tag passes CI, manually dispatch **Publish DepVoyage to PyPI** on the matching tag. The workflow checks the version, runs core tests, builds and tests the artifacts and publishes with short-lived credentials. Verify `uv tool install depvoyage` and `uv tool install --python 3.13 'depvoyage[languages]'` in isolated environments and confirm that both report the released version with `depvoyage --version`.
