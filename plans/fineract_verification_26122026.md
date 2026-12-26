# Verifying DepVoyage on 36 Apache Fineract changes

26 December 2026 · Working tree based on `83db5de` · [Measurements and commit pairs](fineract_verification_26122026.json)

**The PR gate flagged every comparison with missing paths.** Across 36 merges, 30 of 146 changed paths were outside the indexed comparison. Eight reviews required attention for that reason. A change counted in multiple PRs contributes once per PR. These checks verify coverage accounting, source citations and refresh consistency. They cannot determine whether DepVoyage found every affected caller.

| Sample | PRs | Git paths | Reviewed | Omitted | Gate held |
|---|---:|---:|---:|---:|---:|
| [Previous development cases](fineract_retest_26122026.md) | 6 | 29 | 24 | 5 | 2 |
| Additional consecutive first-parent changes | 30 | 117 | 92 | 25 | 6 |
| Total | 36 | 146 | 116 | 30 | 8 |

## What the additional 30 cases verify

The [runner](../benchmarks/benchmark_fineract.py) starts at `25f3aa41` and follows 30 first-parent changes through [c9fdd9e5](https://github.com/apache/fineract/tree/c9fdd9e5541d499a4350437adb8ba1df03e1b7a4). The six earlier PRs are outside this sample. It compares the exact path set with Git using renames as deletion plus addition. For each expected indexed path it checks SHA-256 against committed bytes on both sides, including absence for additions and deletions. It also checks the revisions and omission flags in the PR report.

The expected paths are specific to this sample. The initial benchmark missed the root `build.gradle` in [#7439](https://github.com/apache/fineract/pull/7439). Inspection confirmed that DepVoyage supports this manifest and excludes the auxiliary Gradle script. We corrected the benchmark and replayed the sample. The other omitted paths include workflow YAML, test assets and documentation. [#7491](https://github.com/apache/fineract/pull/7491) alone changed 17 workflow files and zero indexed paths.

At the final revision, a clean index matched the incremental index row for row across files, edges, bindings, excerpts, search terms, Git inventory, co-change history, changed hunks and retained search chunks. An unchanged refresh reindexed and removed zero files. This comparison excludes generation identifiers and timestamps that vary between builds.

## What the Cucumber hints establish

The [opt-in local PR check](../architecture/ENTERPRISE.md#check-cucumber-steps) reads committed features and retained Java from the matching snapshot. It reports candidates separately from indexed path coverage. The following counts cover all recognized step lines in changed features, including lines unchanged by the PR.

| PR | Feature files | Base lines with one candidate | Head lines with one candidate | Distinct Java lines checked on head |
|---|---:|---:|---:|---:|
| [#6334](https://github.com/apache/fineract/pull/6334) | 4 | 1,781 | 1,781 | 96 |
| [#6349](https://github.com/apache/fineract/pull/6349) | 1 | 73 | 166 | 31 |

The verifier checks feature and Java file digests, source line locations and the returned Java excerpt against the pinned Git objects. One example connects [loan details line 517](https://github.com/apache/fineract/blob/f1379a5dc4e1392b51f75eb6c5400f214f426e37/fineract-e2e-tests-runner/src/test/resources/features/WorkingCapitalLoanDetails.feature#L517) with [the Java definition at line 4102](https://github.com/apache/fineract/blob/f1379a5dc4e1392b51f75eb6c5400f214f426e37/fineract-e2e-tests-core/src/test/java/org/apache/fineract/test/stepdef/loan/WorkingCapitalLoanAccountStepDef.java#L4102). Supporting a literal suffix after a quoted argument and an optional word ending recovered ten previously unresolved head lines across both PRs.

All 1,947 head step lines had one match among supported definitions. Each snapshot also contained 22 recognized annotations with unsupported expressions. Those could introduce additional matches. The scan does not resolve runtime glue selection, hooks, data tables or tag behavior. Both PRs still held the optional gate. The synthetic tests cover ambiguity on one source line, shadowed annotation imports, unsupported expressions, missing steps, dirty worktrees, added and deleted features, and missing retained source.

## Performance and checks

Profiling found that a single-name change triggered normalization of thousands of unrelated test filenames. The name filter now skips obvious mismatches and keeps co-change and direct-reference evidence. A synthetic fixture reduced stem computations from 506 to fewer than ten while preserving the suggested tests. The 100,000-file profiling run measured 28.783 ms impact p95 before the change and 10.887 ms afterward.

| Synthetic metric | Run 1 | Run 2 | Run 3 | Target |
|---|---:|---:|---:|---:|
| Initial Files view, ms | 101.877 | 81.760 | 83.610 | <500 |
| Post-write read, ms | 124.22 | 107.49 | 111.74 | <300 |
| Peak memory, MiB | 41.1 | 41.0 | 41.0 | <250 |
| Impact p95, ms | 12.028 | 10.616 | 12.939 | <20 |
| Full pagination, ms | 64.19 | 63.11 | 60.61 | <150 |
| Compact MCP, bytes | 5,476 | 5,476 | 5,476 | ≤6,000 |

These are local synthetic measurements. The [earlier cold indexing variability](fineract_retest_26122026.md#full-checkout) still merits controlled measurement. Test discovery had 517 passes, 110 skips and no failures. Go accounts for 104 skips and optional semantic dependencies or model artifacts for six. Documentation, automation, lint, formatting, targeted type checks, site build, public browser, dashboard and portal checks passed.

## Reproduce and extend

Follow the [pinned Git setup](../architecture/READINESS.md#verify-pinned-git-changes) to fetch the public commits and run both workloads. Python 3.13.7 and the pinned language dependencies were used. Run the offline synthetic checks from this checkout.

```sh
python3 -m unittest tests.test_cucumber_review tests.test_fineract_pilot tests.test_review_reliability
python3 -m benchmarks.benchmark_release
```

The next accuracy study needs separately selected and independently labeled changes, with five workflows per case. Keep all 36 regression cases outside that study. Prioritize validating Cucumber ambiguity against actual runner bindings and checking changes that have meaningful consumers outside these Git trees. No Fineract build, banking workload, external schema request or PR posting was performed.
