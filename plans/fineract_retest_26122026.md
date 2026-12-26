# Apache Fineract retest

> [Further verification on 36 Fineract changes](fineract_verification_26122026.md) includes Cucumber step hints, incremental indexing checks and three performance runs.

26 December 2026 · DepVoyage working tree based on `83db5de` · [Fineract at c9fdd9e5](https://github.com/apache/fineract/tree/c9fdd9e5541d499a4350437adb8ba1df03e1b7a4)

**The optional PR gate now holds both changes with missing coverage.** Across six historical changes, Git reported 29 paths. DepVoyage reviewed 24 and counted the other five as omissions. All five were Cucumber features. DepVoyage still cannot analyze their steps. Keep review advisory until the team has a process for the omitted paths and unresolved calls.

This follow-up to the [original pilot](fineract_26122026.md) records 15 targeted fix and retest cycles, two full passes over six PRs and separate cold index builds. [Machine-readable measurements](fineract_retest_26122026.json) include commit pairs, coverage counts, candidates and test suggestions. The cases informed the implementation. Reserve different cases for the [independent evaluation](plans_26122026.md).

## Historical replays

Each pass used the same first-parent and merge IDs as the pilot, full repository trees, `--git --code` and the merged graph for impact. The first pass ran from #7155 down to #6153. The second ran in reverse after the history fix. Both produced identical path counts, gate decisions and contract candidates. Pre-change suggestions below refer to the second pass. Newly added tests cannot appear in a pre-change index.

| PR | Reviewed / Git | Omitted | Optional gate | Evidence and open questions |
|---|---:|---:|---|---|
| [#6153](https://github.com/apache/fineract/pull/6153) | 3 / 3 | 0 | No flags | No existing test suggested for the search API. |
| [#6334](https://github.com/apache/fineract/pull/6334) | 0 / 4 | 4 | Hold | All changes omitted. The old gate passed an empty comparison. |
| [#6349](https://github.com/apache/fineract/pull/6349) | 10 / 11 | 1 | Hold | The mapper test was suggested. Review the omitted scenario separately. |
| [#6350](https://github.com/apache/fineract/pull/6350) | 1 / 1 | 0 | No flags | The mapper changed. Verify rounding with behavioral tests. |
| [#6869](https://github.com/apache/fineract/pull/6869) | 3 / 3 | 0 | No flags | Standard indexing missed the cross-module test. See the compiler check below. |
| [#7155](https://github.com/apache/fineract/pull/7155) | 7 / 7 | 0 | No flags | Two added fields detected. Registry compatibility still needs checking. |

All five pre-change file reviews with supported inputs returned `UNKNOWN` with `unresolved_calls`. The PR gate checks coverage, traversal and selected errors. A report with no gate flags cannot establish behavioral safety.

## Iteration log

| Cycle | Issue found and change made | Retest |
|---:|---|---|
| 1 | Search terms were stored with a redundant row index. Use the composite primary key for new tables. | On 509 production files in the working capital loan module, SQLite shrank from 233.8 to 193.6 MiB. Time went from 6.51 to 6.59 s. |
| 2 | Maintaining the wide term lookup during each insertion cost time and space. Build it once inside the fresh compiler transaction. | 179.6 MiB and 5.24 s. The rollback test retained the lookup on a failed build. |
| 3 | Repeated edges generated duplicate term writes. Deduplicate ordinary terms within each file and preserve relation-specific keys. | 179.6 MiB and 4.89 s. Sorted checksums of edges, terms, call gaps and excerpts matched the original for all three optimizations. |
| 4 | The Java parser missed Jakarta REST and JAX-RS resources. Join class and method paths with HTTP verbs. | Production files with resolved routes rose from zero to 166 of 170. Verified the loan GET route at [line 111](https://github.com/apache/fineract/blob/c9fdd9e5541d499a4350437adb8ba1df03e1b7a4/fineract-working-capital-loan/src/main/java/org/apache/fineract/portfolio/workingcapitalloan/api/WorkingCapitalLoanApiResource.java#L111). |
| 5 | Simple annotation names can collide with unrelated imports. Check qualification, wildcard imports and local declarations. | Synthetic unrelated, nested and shadowed cases stayed out. The 170-file scan retained 950 resolved routes. |
| 6 | Four resources relied on paths declared in other files. Use javac constant values within the compilation group. | All 16 previously unresolved methods in a seven-file subset resolved. The full sample gained 23 routes. Changes and deletions of a referenced constant refreshed the route. |
| 7 | Avro skipped fields with complex unions. Retain names and summarize bounded unions, maps and arrays. | Local #7155 review found both `customData` additions with type `null\|map<bytes>` at lines 24 and 163. |
| 8 | The PR comparison still omitted added fields. Extend the shared relation rules. | #7155 produced both `added_field` candidates in both interfaces. |
| 9 | Git files outside parser coverage disappeared from indexed comparisons. Track private path fingerprints and compare modes and object IDs. | #6334 now reports four omissions. #6349 reports one. Both set `unreviewed_paths`. |
| 10 | Reports lacked count-only guidance and older Git snapshots could have no inventory. Mark coverage unverified and hold incomplete Git comparisons. | Mixed additions and deletions, older snapshots, Markdown and JUnit tests passed without disclosing omitted names. |
| 11 | Focused MCP could find a line but could not verify it. Read one retained line after scope and digest checks. | Verified all 20 sampled literal search results including the loan API at line 69. Hidden paths, invalid lines, client overrides and stale digests were rejected. |
| 12 | Generated instructions referred to unavailable tools. Select instructions for the local eight-tool profile. | Codex, Claude, Cursor and Copilot templates use `search_code` and `get_evidence`. Full-profile guidance remains available. |
| 13 | Git treated shallow boundary commits as whole-tree additions. Exclude boundary roots from shallow co-change history. | On #7155 the number of paths with two or more apparent commits fell from 8,131 to zero. A real depth-two fixture retained the known edit. |
| 14 | The focused fallback checked length after clipping. Propagate the original clipping flag. | A synthetic long line returned 400 characters with `truncated=true`. All 20 sampled search hits still verified. |
| 15 | Passing JUnit cases omitted coverage counts. Put coverage in suite output for all outcomes. | Verified one reviewed path with zero omissions, held comparisons and suppression of inventory counts for restricted views. |

## Full checkout

The standard build retained source for search. The compiler build used `--git --java` without source retention. Both indexed 8,339 of 9,654 paths and reported zero parse errors. SQLite integrity checks passed. The resource sample uses the pilot's 170 production files containing a line starting with optional whitespace and `@Path(`. The count measures resolved handler edges in those files. It cannot establish that every endpoint works at runtime.

| Measurement | Standard with source | Java compiler |
|---|---:|---:|
| Cold index time | 156.99 s | 315.70 s |
| SQLite size | 496.20 MiB | 4,732.06 MiB |
| All edges | 10,359 | 404,669 |
| Sampled files with resolved routes | 166 of 170 | 170 of 170 |
| Resolved / unresolved routes in sample | 950 / 23 | 973 / 0 |
| Unresolved graph targets across checkout | 36 | 13 |

The standard index took 0.030 s to refresh with no changes and reindexed zero files. The table uses a fresh run after the other test jobs. Two earlier concurrent runs took 84.64 and 179.81 s. The pilot measured 47.65 and 66.22 s. Treat these timings as individual observations on a shared machine.

We also repeated the cold standard build on the same checkout with the same interpreter and source retention. The sequence was updated code (156.99 s), original commit (109.29 s), then updated code again (102.35 s). Both updated builds returned identical relation counts. The original database occupied 497.55 MiB with the shallow history from this run. Investigate standard indexing time on a controlled runner before claiming a speedup.

The compiler build took 315.70 s versus 503.94 s in the pilot. SQLite used 4,732.06 MiB versus 6,124.61 MiB. The count of 188,824 Java call edges and 310,959 unresolved compiler call sites stayed the same. Some gaps concern external or JDK code. The full compiler build overlapped other work and preceded the history correction. We recomputed history separately for the tasklet check. The storage comparison uses fresh databases. Existing databases retain their term table layout.

## Performance checks

The first synthetic run met the CI limits and missed two engineering targets. For a closer comparison, the same interpreter then ran the benchmark against the original commit and this working tree in sequence. Each column is one run.

| Synthetic metric | First run | Original commit | Updated repeat | Target |
|---|---:|---:|---:|---:|
| Initial Files view, ms | 159.118 | 184.271 | 181.397 | 500 |
| Post-write read, ms | 209.8 | 236.37 | 235.53 | 300 |
| Peak memory, MiB | 43.1 | 43.2 | 42.2 | 250 |
| Impact p95, ms | 123.807 | 61.85 | 55.928 | 20 |
| Full pagination, ms | 151.32 | 153.17 | 149.08 | 150 |
| Compact MCP, bytes | 5476 | 5476 | 5476 | 6000 |

On the paired run, the updated code met five of the six engineering targets and all CI limits. Both revisions exceeded the 20 ms impact p95 target. A separate intermediate run of the updated code measured 52.018 ms for impact p95 and 143.83 ms for pagination.

A smaller check indexed the same 509 production Java files with source retention and no compiler. The run order was original (5.08 s), updated (5.27 s), updated (5.31 s), original (5.04 s). This subset excludes Git history and cannot explain all of the full checkout variability.

## Remaining work

Prioritize the standard cold build and the impact latency target alongside these evidence gaps.

1. Give omitted Cucumber scenarios a review path. First link scenarios to step definitions and label ambiguous matches. Keep the optional gate explicit for teams with many intentionally excluded files.
2. Verify custom HTTP annotations, inherited handlers, deployment prefixes and dynamically registered resources against independently checked endpoints. The native parser still leaves 23 paths unresolved in this sample.
3. Retain compiler evidence when available. At the pinned revision, the event tasklet had 20 suggestions before correcting shallow history. Afterward, standard review suggested none and javac suggested only [the test calling the tasklet at line 158](https://github.com/apache/fineract/blob/c9fdd9e5541d499a4350437adb8ba1df03e1b7a4/fineract-provider/src/test/java/org/apache/fineract/infrastructure/event/external/jobs/SendAsynchronousEventsTaskletTest.java#L158). Verify ownership separately.
4. Use a schema registry or project compatibility test for #7155. Review defaults, logical types and nested records separately. No registry was contacted.
5. Add reviewed mappings for business questions. The payment date and amount request returned `UNKNOWN` with `no_mapped_implementation` and `policy_needs_confirmation`.
6. Collect independent labels for 30 new historical changes before estimating accuracy or the value added over other review methods.

## Reproduce and verify

Use the [pilot setup and commands](fineract_26122026.md#baseline-and-reproduction) with the current working tree. Build both Git snapshots with matching extractor settings. For #6334 expect exit 2 with `--gate`, four changed Git paths and zero reviewed. Switch to #7155 and inspect the private JSON report for the two field additions. Protect the databases, which contain private source or fingerprints. No PR comments, checks or releases were posted. No Fineract build or banking workload was executed.

```sh
python3 -m unittest tests.test_fineract_pilot tests.test_change_review tests.test_ci_report
python3 -m benchmarks.benchmark_release
```

DepVoyage test discovery ran 616 tests with 506 passing and 110 skipped. Go tooling accounts for 104 skips and optional semantic dependencies or model data for six. Documentation, automation, type checks, formatting, site build, the private dashboard, authenticated portal and public browser checks passed. The public check now waits for the demo to initialize before inspecting the navigation registry.
