# From one repository to a team of five to ten

Start with a change whose callers you already know. For example, Orders calculates a price in `src/pricing.py`. Its HTTP handler in `api.py` returns that price to Cart and Support. The goal is to follow the same change locally and across all three repositories.

## Run the disposable example

From this source checkout, run the [workflow tests](../tests/test_team_workflow.py) on macOS or Linux with Git and uv installed.

```sh
uv run --no-project --python 3.13 --with-requirements requirements/identity.txt python -m unittest -v tests.test_team_workflow
```

Expect seven passing tests with the identity dependencies installed. The example creates temporary Git repositories, builds private indexes, launches MCP over stdio and uses a temporary Unix socket. Ten synthetic identities use one OS account. Five see both callers and five can see only Cart. Each request must have a distinct audit identity. Without the optional identity dependencies the ten-reader test skips.

## Check one real checkout

Install [from this checkout](../README.md#install-from-this-checkout) for unreleased changes. After upgrading an existing workspace, run one full refresh before selective refresh. Substitute your own directories and paths below.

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

## Choose how teammates read the graph

- **Individual development** — Each developer runs the same folder selection against their own checkouts. Uncommitted edits stay local. Compare branch and commit selections with `depvoyage worktrees list --workspace shop` when results differ.
- **One shared host** — An operator indexes trusted checkouts under a dedicated account and runs the [gateway](../GATEWAY.md) with folder grants. The operator can identify the managed SQLite path from `depvoyage connect --workspace shop --print`. Give teammates the gateway relay configuration only. The direct MCP command and private dashboard have full index access, including searchable source. Use [signed identities](IDENTITY.md) if multiple readers share one OS account.

Before relying on the results, repeat a known change for each access group and check ownership, stale links, audit records and revocation. A restricted reader can get an empty result even when another team depends on the change. Treat impact as review assistance.
