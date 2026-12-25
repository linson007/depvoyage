# DepVoyage Team

**Which callers could my change break, and what should I test before opening a pull request?**

Team is the local-first workflow for developers and tech leads who can review a change using their own checkouts. A startup with three services and a feature team inside a large company can use the same workflow.

The current [open-source project](../LICENSE) is a developer preview. There is no separate Team installation or seat limit.

## A change in Orders

A developer wants to change how Orders calculates a price. The function has one local caller, an HTTP handler. Cart and Support both use that endpoint. Reviewing the function alone would miss the two teams that need to check the response.

| Developer question | Where to look today | Decision |
| --- | --- | --- |
| How does the price reach the API? | Follow symbol references and open the cited handler lines. | Confirm whether the public response changes. |
| Who calls the endpoint? | Review file impact across the selected repositories and check service owners. | Ask the Cart and Support owners to verify how they use the price. |
| Which tests should I run? | Inspect suggested tests, source references and the branch comparison. | Choose tests for the calculation and the response contract. Add coverage where needed. |
| What could I have missed? | Check index status, skipped files, parse errors and unresolved calls. | Record gaps in the pull request before asking for review. |

A route match identifies a possible consumer. Read the caller before claiming it depends on a particular field.

## Try the current workflow

From a trusted Git checkout on macOS or Linux, follow the [installation guide](../README.md#quick-start) and run the following commands. The first command leaves coding agent settings unchanged.

```sh
depvoyage init --yes --client none
depvoyage doctor
depvoyage web
```

Choose a file with a known caller and verify one citation in the dashboard. After editing the caller, run `depvoyage refresh` and check the result again. The [small-team walkthrough](../architecture/SMALL_TEAM.md) extends this exercise to three repositories and includes a disposable test.

The CLI, private dashboard and local MCP server use a local SQLite index. Each developer can work with uncommitted changes. Teammates comparing results should check their repository selections, branches and refresh times.

**Keep the dashboard link private.** The index contains searchable source. A connected local agent can read the entire selected index. For readers with different permissions on a shared host, use the [gateway](../GATEWAY.md).

## Available in this checkout

After indexing the [three-repository example](../architecture/SMALL_TEAM.md#draft-a-team-review), run `depvoyage team-review --workspace shop orders/src/pricing.py`. The CLI prints a private Markdown draft with sample citations, owners, coverage gaps and suggested tests. Add `--json` for tooling. Setup suggests a review command when it finds a handler or publisher linked to a caller in a different file.

In the private dashboard, use **Team review** to inspect caller evidence, edit the draft and download Markdown. The [Commerce sample](https://linson007.github.io/depvoyage/dashboard.html?view=review) offers read-only examples.

## Repeat a review across the team

1. Share the [workspace configuration](../architecture/SMALL_TEAM.md#share-a-portable-workspace). Each developer runs `depvoyage init ~/shop --team-config team.json --client none` against their own checkouts.
2. Follow the suggested caller or open a file from the service map. Select **Review this change** to follow dependencies and inspect cited lines.
3. Under **Choose citations and tests**, select the evidence you want, regenerate the draft and review it before downloading.
4. When working with a shared release, download its scoped baseline and compare it locally with `depvoyage team-review --workspace shop --baseline baseline.json orders/api.py`. Compare commits separately from uncommitted changes.

Keep language support, multi-repository analysis, CLI, dashboard and MCP available in the open-source workflow. Use the same analysis engine and evidence format as [DepVoyage Enterprise](enterprise.md).

## How to evaluate Team

Observe developers reviewing a familiar change and an unfamiliar one. Compare their usual workflow with DepVoyage. Record time to the first verified caller, missed callers, incorrect suggestions and whether reviewers notice a deliberately omitted repository. Check whether a teammate can repeat the review independently.

**Commercial hypothesis.** Keep local use free. Test willingness to pay USD 10–20 per developer per month for optional hosted collaboration with teams that repeatedly need to share reviews. Hosted collaboration and this price range are proposals.

## When to add Enterprise

Consider [Enterprise](enterprise.md) when reviewers regularly need repositories they cannot check out, when teams need a common published revision, or when a platform owner must manage access and audit decisions centrally. Developers should still be able to use Team for work in progress.
