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

From the repository root, run the core suite with Python 3.9+ and SQLite. CI uses Python 3.13 on Linux and macOS.

```sh
python3 -m unittest discover -v
python3 -m unittest tests.test_gateway -v
python3 -m scripts.check_docs
```

Use Python 3.13 for the expanded suite. Node with npm, Go and a JDK enable compiler checks. Look at the skipped tests to see which integrations ran.

```sh
python3.13 -m venv .venv
. .venv/bin/activate
python -m pip install -e '.[languages,identity]'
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
