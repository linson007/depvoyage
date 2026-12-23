# Engineering roadmap

The [Spring agent evaluation](SHADOW.md) compares file localization and token use across eight tool configurations. The [public project evaluation](PUBLIC_BENCHMARK.md) covers service wrappers, commerce calls, Kubernetes discovery, Java source sets and a two-process payment trace. The next validation step is an independent set of positive and negative examples, including ambiguous service names and calls across Java modules.

The goal is a defensible change plan before implementation. A working example demonstrates a supported case. A production readiness claim requires evidence from representative deployments.

| Milestone | Current implementation | Next acceptance test |
| --- | --- | --- |
| Revision-aware agent context | [Pinned views, source retrieval and review](CONTEXT.md) with optional SCIP, Springdoc and compatibility checks | Replay independently labeled PR pairs and validate registry policy in staging |
| Agent evaluation | [80 public Spring trials](SHADOW.md) with and without a supplied lookup | Compare native and enriched modes on held-out repositories and measure developer usefulness |
| Python, Java, Go and TypeScript program analysis | [Branch regions, local definitions and control dependencies](INVESTIGATION.md) | Verify against independently labeled programs including exception handlers |
| Automated root-cause analysis | [Rule-based failure classification, propagation paths and code context](INVESTIGATION.md#automated-root-cause-analysis) | Replay independently diagnosed incidents and score explanations separately from service identification |
| Git and configuration correlation | [Current commit, revision comparisons and timeout settings](OPERATIONS.md#investigate-a-deployment) | Evaluate older regressions across successive deployments and actual process overrides |
| Incident replay | [35 synthetic scenarios](EVALUATION.md#incident-replay) with separate service, mechanism and abstention scores | Freeze independent labels for real incidents before scoring |
| Local investigation | [Candidate prioritization and digest checks](OPERATIONS.md#optional-local-prioritization) | Evaluate iterative hypothesis generation against competing explanations with human review |
| Deployment | [Polling, native shard publication, SSH session selection and policy gate](OPERATIONS.md) | Exercise separate hosts, production identity policy, replica freshness, collector delivery and failover |
| Shared access | [Signed-identity load test](TEAM.md) with concurrent refresh | Run a supervised pilot with representative permissions, workloads and recovery drills |
| Cross-provider planning | [Local integration and evidence report](PROVIDERS.md) with optional exports, live stdio queries, scoped traversal, declared policy checks and an offline dashboard. Combined and compiler-enabled native views each recovered six selected links in a five-repository fixture | Evaluate held-out workflows with realistic broker namespaces and compare latency and agent costs across all modes |
| Agent change investigation | Both [cancellation workflow regressions](README.md#replay-the-cancellation-investigation) passed over stdio MCP on eight fictional files. Two consumers, 14 verified citations and one declared type conflict. Removing the staging observation disconnected tracking while preserving carrier cancellation | Evaluate whether an agent independently identifies the reservation restriction and missing carrier policy on a held-out request with independently labeled evidence |
| Compiler-backed call graph and cross-file flow | [Compiler analysis](COMPILER.md) covers typed calls in TypeScript, Java and Go, scoped diagnostics and Python import flow. The [Go tests](#go-two-result-initializers) cover parallel assignment and branch joins. | Check positional reassignments through nested exhaustive branches |
| Hierarchical slicing | [Directional slices](SLICES.md) group facts by source region and track supported Python branches, loop paths and overwritten values. | Check the same first-iterable and filter distinction with a nested async dictionary comprehension |
| Business capability discovery | [Scoped MiniLM evaluation](DISCOVERY.md#fictional-request-evaluation) retrieved 10/12 fictional targets in the top five and returned empty lists for 15/20 negatives at 0.25 | Tune the cutoff on separate calibration data and verify on independently labeled requests with mixed node types |
| Federated identity | [Federated gateway](IDENTITY.md) verifies signed access tokens and intersects grants. An offline simulated issuer tests key overlap, retirement, policy failures and recovery | Rehearse the documented rotation procedure with a staging provider and relay |
| Multi-repository evaluation | [Public two-repository regression](EVALUATION.md) with 31 expected method pairs and one historical field change, a synthetic scale benchmark and a [four-repository synthetic radio replay](EVALUATION.md#synthetic-radio-network) with frozen labels (3/3 pairs per snapshot, one runtime publisher unscored) | Evaluate a separate held-out application and historical changes with independent labels |

## Provider evaluation priorities

The [five-repository comparison](PROVIDERS.md#comparison) shows what each adapter adds to one workflow. Use the compiler-enabled native run as the baseline for the next evaluation. Freeze expected paths and explicit partner decisions before inspecting predictions. Report how often a provider adds a new correct path, merely corroborates an existing path, or introduces a wrong one. Measure index maintenance, agent latency and token use separately.

## Detailed coverage

<details>
<summary>Compiler-backed call graph and cross-file flow regression details</summary>

[TypeScript compiler](COMPILER.md) resolves renamed imports, argument and return dependencies.
Scoped status counts unresolved TypeScript, Java and Go calls separately and samples up to 25 visible sites per language with digest-backed evidence.
Tests cover mixed CR and CRLF evidence and raw analyzer sample positions.
Go parses unchanged source and maps byte offsets to evidence lines and UTF-16 sample columns.
A refresh regression verifies that a bare CR inside a line comment hides both resolved and unresolved calls.

Python uses symbol tables, Java uses javac and Go uses go/types.
Tests cover shadowed parameters, overloads, local packages and mixed-language rebuild parity.
Go resolves explicit generic function calls.
A Go regression verifies argument flow for parenthesized method expressions and bound calls, including stale edge removal after switching to an indirect call.
A declaration-only edit that turns a generic call into a slice lookup removes stale calls and flows and matches a clean rebuild.

Switching a Go parameter alias between two concrete receivers via an interface selects only the concrete method or reports one digest-backed `no_body` site with no implementation edges.
A second regression changes a wrapper’s embedded field from `Retail` to an interface embedding `Rate` to `Wholesale`.
Bound calls and parenthesized method expressions preserve argument positions and return paths for concrete methods.
Interface promotion yields two cited `no_body` sites and no implementation edges.

Each edit recompiles only the affected repository, preserves sibling methods and diagnostics, and matches an eight-table rebuild.
Unchanged refreshes skip Go compilation.
Six two-repository pointer-receiver tests cover same-package and imported `pricing.Retail` methods.
Only `shop/rates.go` changes as the direct or inner field switches from `*Retail` to `Retail` and back.
When `Wrapper` embeds `*Intermediate`, all five calls resolve exclusively to `Retail.Price` in every state, including `(Wrapper.Price)(w, units, extra)` and `makeWrapper().Price(units, extra)`.
Both layouts report zero unresolved shop calls.

With direct embedding or a value `Intermediate`, the middle state loses exactly those two implementation paths and reports two `no_declaration` samples on lines 9 and 13 at UTF-16 column 19.
Restoring the pointer clears both gaps.
All six tests retain both factory calls and verify exact positional flows and bidirectional return paths for every resolved site, including `makeWrapperPtr().Price(units, extra)` on line 17.
They check caller lines, excerpts and digests, unchanged sibling evidence and diagnostics, and denied cross-repository evidence access in both directions.

Edits recompile only shop, unchanged refreshes skip compilation and every state matches a clean eight-table rebuild.
These tests check static resolution only and do not evaluate nil receivers at runtime.
A two-repository edit from `Retail` to both concrete types at equal depth to `Wholesale` removes both call forms’ implementation paths during ambiguity and reports two scoped `no_declaration` samples with verified UTF-16 columns and excerpts.

Recovery clears both gaps and links only to `Wholesale`.
All three states preserve sibling evidence and match clean eight-table rebuilds.
With `Retail` embedded through `Intermediate`, adding and removing a direct `Wholesale` field switches both call forms exclusively to `Wholesale.Price` and back to `Retail.Price`.
All three states preserve argument positions, return paths and scoped evidence, with no stale edges or unresolved shop calls.

Repository-only recompilation, unchanged refreshes and eight-table rebuild parity also pass.
The local `pricing` package regression verifies the same guarantees for direct imported embeddings.
Both call forms preserve positional arguments and bidirectional return paths exclusively for the selected concrete method.
Embedding `pricing.Pricing` removes implementation paths and yields exactly two scoped `no_body` samples with verified caller evidence.

Switching to `pricing.Wholesale` clears both gaps and leaves no stale retail edges.
Two additional pointer-receiver regressions cover same-package and imported pricing methods.
Only `shop/rates.go` changes.
Adding `*Alternate` backed by `Wholesale` alongside `*Intermediate` backed by `Retail` makes all five calls ambiguous at equal depth.
Neither implementation retains call or flow paths.
The five scoped `no_declaration` samples match excerpts and digests at UTF-16 column 12 on lines 3, 6 and 17 and column 19 on lines 9 and 13.

Before addition and after removal, only `Retail.Price` resolves, with exact positional arguments, bidirectional return paths and no gaps.
Both factory calls, sibling evidence and diagnostics, and cross-repository evidence denial hold throughout.
Only shop recompiles on edits, unchanged refreshes compile nothing and all three states match clean rebuilds across eight tables.
Two more regressions keep both pointer embeddings fixed in the same-package and imported layouts.

Adding a value-receiver `Wrapper.Price` in `shop/rates.go` resolves all five sites exclusively to that method with no shop gaps.
Removing it restores the original five gaps and clears all implementation paths.
Both layouts passed the same flow, evidence, isolation and rebuild checks.
Two further regressions add and remove a direct `*Wrapper` method in both layouts.
Only `Bound`, `Pointer` and `TemporaryPtr` resolve to `Wrapper.Price`. `Value` and `Temporary` retain `no_declaration` on lines 9 and 13 at UTF-16 column 19 without fallback.

Removal restores all five gaps and clears implementation paths.
Both layouts pass the same flow, factory, evidence, isolation, recompilation and eight-table rebuild checks.
Two receiver-only regressions in both layouts keep the ambiguous embeddings, method identity and body fixed.
Changing `Wrapper` to `*Wrapper` in `shop/rates.go` preserves `Bound`, `Pointer` and `TemporaryPtr`.
Only `Value` and `Temporary` lose call, positional argument and return paths, with exactly two cited `no_declaration` samples on lines 9 and 13 at UTF-16 column 19.

Reverting restores exclusive `Wrapper.Price` resolution at all five sites.
Both cases pass the same factory, evidence, isolation, recompilation and eight-table rebuild checks.
Two caller-only regressions keep value embedding fixed for same-package and imported `Retail`.
Switching `w` to `makeWrapper()` in `shop/api.go` removes only `Bound`’s `Price` call, positional flows and bidirectional return paths.
The factory resolves and shop gains one `no_declaration` sample on line 3 at UTF-16 column 12 alongside the gaps on lines 9 and 13.

Reverting restores those paths and removes the extra factory call and sample.
Both layouts pass the evidence, isolation, recompilation and eight-table rebuild checks in all three states.
Two further tests edit only `shop/api.go` in both layouts.
Assigning `makeWrapper()` to a local and then reverting keeps exactly one factory call in `Bound`.
Only the addressable local resolves to `Retail.Price` with both positional flows and bidirectional return paths.

Scoped `no_declaration` counts go from three to two and back to three.
Both tests verify shifted lines, UTF-16 columns, excerpts, digests, sibling isolation, shop-only recompilation, unchanged refreshes without compilation and eight-table rebuild parity.
Two indexed receiver tests change only the parameter in `shop/api.go` from `[]Wrapper` to `map[int]Wrapper` and back in both layouts.
Only the slice element in `items[0].Price(units, extra)` resolves to `Retail.Price` with exact argument flows and bidirectional return paths.

The map adds one `no_declaration` sample on line 3 at UTF-16 column 12, taking shop counts from two to three and back to two.
Other calls and factories remain intact.
Both layouts pass current and stale digest checks, sibling isolation, shop-only recompilation, unchanged refreshes without compilation and eight-table rebuild parity.
Two further tests in both layouts switch only the map value type in `shop/api.go` from `Wrapper` to `*Wrapper` and back.

Neither lookup is addressable.
Only the pointer value restores `Bound`’s exclusive `Retail.Price` call, both positional flows and bidirectional return paths.
Reversal removes all three kinds of paths.
Scoped `no_declaration` counts are 3, 2 and 3.
The same evidence, isolation, compilation and rebuild checks pass.
Two tests keep `map[int]Wrapper` and value embedding fixed in both layouts.
Copying `items[0]` into a local in `shop/api.go` adds an assignment flow without a factory call.

Only the local resolves to `Retail.Price` in `Bound`.
Reverting removes the assignment, call, positional flows and bidirectional return paths.
Shop reports 3, 2 and 3 scoped `no_declaration` sites.
Both tests verify shifted evidence, stale digest rejection, sibling isolation, shop-only recompilation, unchanged refreshes without compilation and eight-table rebuild parity.
Two caller-only regressions replace the direct map lookup in `shop/api.go` with `for _, local := range items` and revert it.

For same-package and imported methods, only the range form adds `items` to `local` flow on line 3 and resolves `Bound` to `Retail.Price` on line 4.
Reverting removes that flow, the call, both positional argument flows and the return path in both traversal directions.
Scoped `no_declaration` counts are 3, 2 and 3.
The loop shifts the two remaining gaps to lines 12 and 16 at UTF-16 column 19.
Both layouts verify excerpts, digests, stale digest rejection, factory calls, sibling isolation and denied cross-repository evidence access.

Only shop recompiles on edits, unchanged refreshes skip compilation and all states match clean eight-table rebuilds.
A named-map assignment test excludes keys, blank destinations and slice ranges.
Two regressions for same-package and imported Retail methods change only the range expression in `shop/api.go` from `items` to `makeItems(items)` and back.
The line 3 call replaces direct flow with a three-edge path through the factory parameter, its return on line 22 and `go_returns` to `local`.

Reverting removes the call and both caller-specific flows while retaining the factory body flow.
All six states verify exact edges and paths in both directions, promoted `Retail.Price` on line 4 with both arguments and return flow, and two scoped shop gaps on lines 12 and 16.
Evidence and isolation checks, stale digest rejection on edits, shop-only recompilation on edits, unchanged refreshes without compilation and eight-table rebuild parity passed.

Two more regressions keep `for _, local := range makeItems(items)` fixed for same-package and imported methods.
Changing only line 22 of `shop/api.go` from `return input` to `return map[int]Wrapper{0: {}}` removes the parameter-to-return edge, its excerpt and every path from `items` to `local`.
Reverting restores the exact dependencies and excerpt.
All six states retain the factory call, argument and return-to-local edges, promoted `Retail.Price` with both positional arguments and return paths, and two scoped `no_declaration` sites on lines 12 and 16 at UTF-16 column 19.

Exact edge and bidirectional path checks, current evidence, stale digest rejection, sibling isolation and eight-table rebuild parity passed.
Only shop recompiled on edits and unchanged refreshes skipped compilation.
Two further regressions keep the same loop fixed and allocate a new map in every state.
Only line 22 of `shop/api.go` changes from `map[int]Wrapper{0: {}}` to `map[int]Wrapper{0: input[0]}` and back.
In both layouts only the middle state has the parameter-to-return `go_flows` edge, its exact excerpt and the three-edge path from `items` to `local` in both traversal directions.

No direct shortcut appears.
All six states preserve the factory call, argument and `go_returns` edges, both promoted `Retail.Price` argument paths, return paths and the two scoped diagnostics.
Current digests, stale evidence rejection on edits, unchanged sibling evidence, cross-repository isolation and eight-table rebuild parity passed.
Only shop recompiled on edits and unchanged refreshes skipped compilation.
Two more regressions keep `range makeItems(items)` and `return map[int]Wrapper{0: copied}` fixed for same-package and imported Retail methods.

Only line 23 of `shop/api.go` changes from `copied := Wrapper{}` to `copied := input[0]` and back.
Only the middle state cites the assignment and connects `items → input → copied → factory return → local` in both traversal directions, with evidence on lines 3, 23, 24 and 3 and no shortcuts.
All six states retain the line 24 return excerpt and flow from `copied`, the factory call, argument and `go_returns` edges, promoted `Retail.Price` positional and return flows and two scoped `no_declaration` samples.

Stale digest rejection, unchanged sibling evidence, cross-repository evidence denial and clean eight-table rebuild parity passed.
Edits recompiled only shop and unchanged refreshes skipped compilation.
Two overwrite regressions keep `copied := input[0]` and `return map[int]Wrapper{0: copied}` fixed for same-package and imported Retail methods.
Inserting `copied = Wrapper{}` removes the line 23 input edge and its evidence and shifts the return evidence from line 24 to 25.

Removing the overwrite restores the exact four-edge path in both directions without shortcuts.
All six states retain the factory call, argument, copied-to-return and return-to-local edges, promoted Price calls with positional and return flows, and two scoped shop diagnostics on lines 12 and 16.
Current excerpts and digests, stale evidence rejection, sibling isolation, shop-only recompilation on edits, unchanged refreshes without compilation and clean eight-table rebuild parity passed.

Focused checks cover earlier reads, self-dependent writes, conditional overwrites and shadowed locals.
A regression verifies that same-name locals in sibling blocks and a later function-body declaration feed only their own calls or return.
A second case checks that a forward jump preserves declaration identity.
A type-switch regression verifies separate input flows to the implicit case and default variables, excludes the shadowed parameter from the return and preserves its use after the switch.

Clause reachability is not evaluated.
Go tracks multiple straight-line statements per arm of a function-body `if/else` with no initializer or a short declaration of fresh, nonblank names with one expression per name or a [direct two-result call](#go-two-result-initializers).
For each go/types local overwritten in both arms, only the final writes reach subsequent reads.
Exact flow and line tests cover incoming reads, intermediate reads, arm-specific reads of final writes, two locals, unread superseded writes and a later unconditional overwrite.

The original single-assignment factory tests still cover constant arms.
Two additional refresh tests insert and remove multi-statement arms in `shop/api.go` for same-package and imported Retail methods.
In the middle state, lines 25–26 and 30–31 retain separate input and copy evidence.
Constant replacements remove the line 23 initializer edge and disconnect `items` from the range local in both traversal directions.
Return evidence moves from line 24 to 35 and back.

Reversal restores the four-edge path.
All six states verify exact excerpts, factory and promoted Price edges, two scoped shop gaps, sibling isolation and clean eight-table rebuild parity.
Edits reject stale digests and recompile only shop.
Unchanged refreshes skip compilation.
Arms support single-name assignments, two-name local reassignments, single-name short declarations and expression statements.
Initializer and condition reads keep their incoming evidence.

Exact edge tests cover a shadowing declaration, a guard call, an intermediate arm read and a later unconditional overwrite.
Two map-range factory regressions change the binding in `shop/api.go` from `if copied := copied` to `if chosen := copied` and back, updating the condition to use that binding.
With both arms assigning `copied = Wrapper{}`, only the distinct binding disconnects `items` from the range local.
The line 23 input and line 24 initializer edges survive throughout.

The line 29 return reads the outer local’s post-branch value.
Both same-package and imported Retail layouts passed exact edge and bidirectional path checks, unchanged factory and promoted calls, current excerpts and digests, stale digest rejection, two scoped shop gaps, sibling isolation and clean eight-table rebuild parity in all three states.
Edits recompiled only shop and unchanged refreshes skipped compilation.
Multi-name initializer tests verify positional edges at each expression’s line, incoming reads in the guard, shadowing by go/types identity and later unconditional overwrites.

Two more factory tests change only the first binding and its guard use in `if copied, alt := copied, fallback; copied == alt` to `chosen` and back.
Both constant arm assignments stay fixed.
In both Retail layouts, line 25 keeps the two flows separate.
Only the middle state disconnects `items` from the range local in both directions.
The line 30 return then uses the outer value written by both arms.
All six states passed the same call, evidence, diagnostic, isolation, recompilation and eight-table rebuild checks.

Blank bindings, unsupported multi-result calls, other unsupported initializers, missing alternatives, shadowed outer targets, self-dependent single-name writes and nested control flow retain conservative flow.
A regression checks that assigning a function literal directly in the function body drops an unread input to an uncaptured local, while a literal in a branch arm preserves that input.
Go retains all writes to captured locals without predicting closure execution.

A regression checks that calling a previously declared closure between writes preserves the intermediate input edge while unrelated and shadowed locals still allow pruning.
A `goto` disables pruning.
Pointer aliases and general control flow remain unsupported.
Static range flow does not distinguish entries or model zero iterations

</details>

<details>
<summary>Hierarchical slicing regression details</summary>

[Directional slices](SLICES.md) group evidence by enclosing syntax.
Python tests cover true/false guards, repeated and annotated writes, zero iterations and loop-carried definitions in while, for and async for loops.
Nested tuple and list patterns support starred names and repeated writes in assignment order.
Compatible tuple and list literal rows supply position-specific data and direct call results under a shared whole-iterable guard.

Unknown or mismatched rows retain conservative local flow.
Direct literals and local names with one reaching literal assignment both yield 512 direct positional data edges for two 256-element rows.
Named rows preserve assignment-time inputs and imported call lines across truth tests, single identity checks against `None` and direct builtin `len(rows)` and `bool(rows)` checks before and inside the loop.
Forward and backward tests cover lexical shadowing, unsupported calls and mixed escaping reads.

Unrelated lambda reads before and inside loops preserve positional flow, including reads of shadowing lambda parameters.
An indexing regression verifies that a later local write reaches a body lambda but excludes identical calls in a function default and decorator.
A Python regression verifies HTTP, publish and subscribe evidence on lambda parameters, replacement of a literal URL with an unresolved target on refresh and exclusion of shadowed same-file calls.

A regression after a `try` block excludes call and return edges for a lambda parameter while retaining both edges for a direct call on the next line.
Capturing the collection or exposing it through a default keeps whole-name flow.
Direct read checks reject shadowed calls in lambdas and comprehensions.
An indexing regression covers invalid scope declarations alongside imports and verifies whole-name flow.
Forward and backward tests cover unrelated synchronous list, set and dict comprehensions before and inside loops.

The first iterable reads enclosing values.
Target names stay local across filters and later clauses without leaking into surrounding data, call or return edges.
The named 512-edge case exercises both builtins and an unrelated comprehension.
One scope traversal resolves each independently.
Same-line defaults in functions named `listcomp`, `setcomp`, `dictcomp` and `genexpr` preserve parameter shadowing and unshadowed builtin reads in Python 3.11 and 3.13 tests.

Each occurrence is checked for possible escape or mutation.
Potentially unbound names, competing writes and possible mutation or escape retain whole-name flow.
Tests verify that body reassignments leave the iterable read unchanged and only successful iterations replace a parameter target.
Forward and backward slices verify nested break and continue targets, writes across while-else and for-else paths and dead call pruning.

Nested returns and raises stop propagation.
A 256-local regression for while loops and simple and unpacked forms of both for and async for checks reaching writes and an 8 MiB peak allocation budget for local analysis with parsing excluded.
Forward and backward tests cover guarded same-file calls, arguments and nested call results while excluding unrelated return inputs.
Adding a continue removes stale imported arguments and results in one caller, preserves sibling repository evidence and matches a clean rebuild across six tables.

A pattern edit also removes stale imported result bindings while retaining sibling digests.
Swapping named literal positions moves imported results and adding a competing definition clears them.
Changing a safe read to an escape and back removes and restores positional results while keeping call and argument bindings.
Changing a comprehension filter to expose `rows` and back, switching an unrelated lambda to a row capture and back, or introducing and removing module-level `len` or `bool` shadowing, also removes and restores the positional result without moving call or argument evidence.

Each edit refreshes only the caller, preserves sibling evidence and digests and matches a six-table rebuild.
Synchronous list, set and dict tests cover aliased imports in filters, later iterables and results, nested target shadowing, and reaching positional and keyword arguments.
Only direct element, key and value calls supply collection results.
A Python 3.13 regression preserves sibling comprehension call and result bindings across local writes in nested function, lambda and class bodies.

Rebinding the alias in a nested function default suppresses both bindings.
Introducing and removing unpacked target shadowing refreshes only the caller, removes and restores imported links in both slice directions, preserves sibling evidence and digests and matches six-table rebuilds.
Async list, set and dict regressions cover mixed clauses, reaching writes across suspension, alias and module lookup, local target attributes and direct or directly awaited collection results.

Nested calls retain call evidence without supplying results.
The mixed async fixture verifies the same two-repository shadowing and rebuild guarantees.
Standalone `async for` tests verify a single iterable read, ordered target resets, writes across await and continue, exhaustion through else, nested exits and terminating paths.
Async unpacking uses whole-iterable evidence.
Adding and removing a continue refreshes only the edited caller, removes and restores imported call, argument and result evidence with verified lines and digests, preserves sibling evidence and matches six-table rebuilds.

Forward and backward slices cover directly awaited imported factories in both loop forms, including repeated and starred targets.
Wrapping and restoring one await refreshes only the caller and removes and restores exactly three result edges.
Positional and keyword arguments, calls, a second loop result and sibling evidence remain intact.
All three states verify caller lines and digests and match clean six-table rebuilds.

Forward and backward slices verify directly awaited imported calls at matched positions in inline and safely reaching named rows of synchronous loops.
Wrapping and restoring one nested await removes and restores only its repeated target occurrence’s result.
All three states preserve assignment-time arguments, other results and sibling evidence, verify call lines and digests and match clean six-table rebuilds.
Each edit refreshes only the caller.

Two sequential synchronous loops sharing a named literal preserve independent positional data and imported results in both slice directions.
Changing only the second pattern and restoring it removes and restores one awaited result while preserving the first loop, direct results, assignment-time arguments and sibling evidence.
Each edit extracts only the caller.
All three states verify lines, digests and six-table rebuild parity.

The wide fixture checks 512 positional edges per loop.
An earlier nested list or tuple capture preserves later positions when the write is unread or every live read is a direct truth test, a single `is None` or `is not None` comparison in either operand order, or a direct unshadowed `len(part)` or `bool(part)` call.
Shadowed and indirect calls or unsupported arguments keep whole-name flow.
Chained comparisons, equality and deferred captures retain whole-name flow.
Both slice directions cover shadowing, definite replacement, mutation, escape and closure capture.
Both directions retain guard evidence inside and between loops.

Escaping Boolean operands, mixed safe and unsafe reads, dynamic local access and aliases keep whole-name flow.
Forward and backward slices cover direct builtin reads of captures in eager comprehension filters, later iterables (including nested eager comprehensions), list and set elements and dictionary keys and values, including later target bindings, first-iterable scope, enclosing and module shadowing and mixed escaping reads.

The nested fixture truth-tests all 256 captures, applies both builtins directly, in filters, in a list element and in a later iterable to each and checks 512 positional edges per loop.
One refresh test adds and removes a mutation.
Another replaces a truth test with a Boolean escape and restores the test.
A third adds and removes an escaping read under a `None is not part` guard.
A fourth introduces and removes local `bool` shadowing between loops in one repository.

Three more introduce and remove comprehension-local `bool` shadowing in a set filter, a dictionary value and a list comprehension’s second iterable.
An eighth shadows and restores `bool` in the async clause before a synchronous second iterable.
Mixed eager comprehensions in both clause orders preserve direct builtin reads in filters, later iterables and results across suspension.
Both slice directions verify guard evidence, first-iterable scope and fallback for shadowing, mutation and escape.

Two 256-column rows retain exactly 512 positional edges per synchronous loop.
Nested eager async list tests verify guard evidence in both slice directions.
Inner targets named `bool` or `len` preserve builtin reads in their first iterable and 512 positional edges per loop at 256 columns.
A matching outer target forces whole-name flow only in the later loop.
A ninth refresh regression adds and removes that outer `bool` binding.

A tenth refresh regression changes only the second name in a later unpacked async target to `bool` and back.
Forward and backward slices verify that a later outer binding of `bool` or `len` shadows the builtin in an earlier filter’s nested first iterable.
Only the second loop falls back to whole-name flow.
With both names bound only by the inner target, the filter variant retains exactly 512 positional edges per loop at 256 columns.

Moving the nested async list into the outer list’s first iterable preserves the enclosing builtin even when both the inner target and a later unpacked outer target bind the same name.
Both slice directions verify guard inputs, positional data and imported results for both loops with `len` and `bool`, including the contrasting filter fallback.
With both names bound in both targets, two 256-column rows still yield exactly 512 positional edges per loop.

An eleventh two-repository refresh test moves the nested `bool` read from the first iterable into the filter and back with the later binding unchanged.
Deferred reads retain whole-name flow.
Each regression clears and restores both later imported results while preserving the earlier result and assignment-time calls and arguments.
Each edit extracts only the caller.
All three states verify exact lines and digests, unchanged sibling evidence and six-table rebuild parity.

Generator expressions, comprehensions inside lambdas and attribute or subscript targets still trigger whole-function merging

</details>

## Go two-result initializers

In a named function, including nested blocks and the bodies of expression switch, type switch and select clauses, `chosen, spare := first, second` links each expression only to its matching binding at the expression’s source line. Both names must be fresh and nonblank. The analyzer uses go/types identity to separate same-name locals in nested and sibling blocks. In `chosen, spare := Pair(items)`, the two bindings receive indexed results at the call line, including when the call is parenthesized across lines.

Local `var chosen, spare = first, second` and `var chosen, spare T = Pair(items)` follow the same rules in those scopes. The type is optional. Each grouped specification is checked independently, so a blank destination skips only its own pair. Package-level declarations, declarations inside function literals, uninitialized pairs and comma-ok map lookups, receives and type assertions have no positional binding edges. Exact edge counts verify grouped shadowing, separate expression lines, multiline calls, independent argument evidence and a later single-name overwrite.

For an `if` directly in a function body with an `else` block, `if chosen, spare := Pair(items); spare == nil` can bind two fresh, nonblank names. The call must resolve to a snapshot body with two results and at least one return. Every return outside nested function literals must supply two explicit expressions or forward a direct call to another eligible helper. The analyzer memoizes eligibility before visiting callers. A cycle invalidates the whole forwarding chain, even with explicit base cases. For `return Pair(input)` in `Wrap`, each `go_returns` edge links the same result index in `Pair` and `Wrap` at the call line. There is no unindexed shortcut. The analyzer combines alternatives by position. It records expression dependencies at their source lines and emits `go_returns` at the caller from `return:<function>:0` to `chosen` and `return:<function>:1` to `spare`. Single results keep `return:<function>`. Guard reads, shadowing and exhaustive overwrite checks use the existing local analysis. A guard read alone adds no data dependency to an arm assignment.

A two-name `=` in a named function body or inside any number of standalone blocks accepts distinct, nonblank locals. Statements run through the same analysis in source order. An assignment can update an outer local and a shadowing inner local together. After block exit, the outer write still reaches reads and the inner declaration stays separate from same-name siblings. Both expressions and all call arguments read the incoming go/types variables before either destination changes. Thus `a, b = b, a` swaps dependencies and `a, b = b, b` uses only the incoming `b` twice. Eligible direct and forwarded calls supply indexed results at the call line. Each position can independently discard an unread prior write, including a fresh pair declaration. Earlier reads keep their original version. Tests check exact edges, lines and paths in both directions for swaps, overlapping reads, a shadowing block and a multiline call followed by a single-name overwrite.

A function-body `if` with a block `else` also accepts two-name reassignments directly in straight-line arms. Both operands, including arguments to a two-result call, read the latest versions in that arm before either write takes effect. Guard reads retain incoming evidence. A later read in the same arm can keep an intermediate write or a final write even if an unconditional assignment later replaces the join. Only a destination written in both arms can drop its unread incoming write. A shadowing declaration in one arm leaves the outer variable’s incoming evidence intact. One-sided writes to outer variables conservatively share the incoming node. In arms with supported parallel reassignment, an `if` initializer local has no post-branch join. Exact edge tests verify that `b = t` reads the new `t` after `t, a = y, z` and still reads the initializer in an opposite arm that leaves `t` untouched.

Parameters, package variables, repeated or blank names, non-identifier targets, captured destinations and functions containing `goto` are excluded. A missing block alternative, unsupported initializer or arm statement, nested block, nested control flow or function literal in an arm expression disables positional reassignment analysis for the whole branch. Single-name self-dependent assignments also prevent pruning. Loops, clauses, headers and function literals get no two-name reassignment edges.

Indirect, unresolved and bodyless calls, bare returns, unsupported forwarding alternatives, comma-ok lookups and other tuple sizes do not enable this pruning. For ordinary statements, mixed new and reused names, blank destinations and declarations with more than two names get no positional binding edges. Independent calls and argument flows remain visible. Ordinary short declarations must be direct statements of an `ast.BlockStmt`, `ast.CaseClause` or `ast.CommClause`. Each clause and nested block is processed separately. Select communication headers, switch and loop headers and nested `if` initializers remain excluded. A comma-ok receive such as `case v, ok := <-ch:` adds no positional edges from the channel. Body reads can still refer to `v` and `ok`. Function literals contribute no bindings to the enclosing function. The graph shares helper nodes across call sites and does not predict which return executes.

Exact edge tests cover sibling clauses reusing names, shadowed parameters, separate expression lines, a multiline call and a nested block with no duplicate edges. A select regression checks receive, send and default bodies together, including an unread initializer followed by an overwrite. The send header retains its independent call and argument evidence. Channel readiness and synchronization are outside the analysis. Each implicit type-switch variable receives its own guard flow and feeds the matching initializer position. The analyzer retains conservative writes within clauses and does not predict clause reachability.

Same-package and imported helper regressions cover function-level short declarations, typed local `var` pairs and two-name reassignments, nested blocks, straight-line if/else arms, function-level `if` initializers, an expression-switch case, a type-switch default, a select receive case and a select default, each with direct calls and calls through a fixed forwarding wrapper. They change only the leaf from `return input, nil` to `return nil, input` and back. The input follows the selected position in both traversal directions. Only the first position reaches the range local through `selected`. The wrapper tests check both return boundaries in both directions and exclude paths across positions. The 132 states (including 24 select, 12 local `var` and 36 reassignment states) check exact calls, arguments, indexed returns and local flows, scoped diagnostics, excerpts and digests, sibling isolation, unchanged refreshes without compilation and parity with a clean rebuild across eight tables. Edits reject stale evidence and recompile only the affected repository.

The 12 branch states passed with a fixed caller assigning the helper results in one arm and `nil, nil` in the other. Both unread initializers disappear. The path from `items` to the range value disappears on the leaf edit and returns on reversal in all four layouts. Each state passed the traversal, evidence, repository isolation, refresh and rebuild checks above. Exact-edge regressions also cover swaps, overlapping reads, shadowing, intermediate writes and a multiline call whose first result survives only inside its arm after a later overwrite.

Run the usual index command with `--go` after upgrading. The first refresh of an existing Go-enabled index rebuilds it so unchanged files gain the new branch relationships. Later refreshes skip unchanged files again. The regression in `test_go.GoTests.test_refresh_previous_go_analyzer` verifies both refreshes and checks that the rebuilt index includes the branch evidence.

The 12 nested reassignment states passed with both locals initialized before the block and read after it. Neither initializer survives. In both helper layouts, direct and forwarded calls connect `items` to the range local only when the leaf returns its input first. Exact edges and bidirectional paths exclude shortcuts. Each state passed the evidence, isolation, compilation and eight-table checks above. Separate tests cover a swap and overlapping reads across scopes, a sibling declaration, and a call that reads the previous second destination before a later overwrite removes only its result edge.

The reassignment increment passed 19 focused Go tests. All 12 new refresh states passed with the caller fixed at `chosen, spare = (Pair(items))` or its imported or forwarded equivalent. Neither unread initializer survives. Only the first result reaches the range target, so the path from `items` disappears on the leaf edit and returns on reversal. Calls and arguments stay fixed. These runs verified the evidence, isolation, recompilation and eight-table checks above.

The select increment passed all 86 tests in `test_go`. Offline discovery passed 234 of 238 tests in the isolated checkout. Three gateway tests and the identity relay test could not bind their temporary Unix sockets (`PermissionError`), including on a focused retry.

## Verification

Run `.venv/bin/python -m unittest discover -v` from the repository root with the optional grammars installed. Run `.venv/bin/python -m benchmarks.benchmark --pairs 5000 --queries 200` for the synthetic baseline. Report the corpus and measurement method with each result. Real incidents and private repositories require independent permission to publish.


## Mixed-language release check

Install the [optional compiler tools](COMPILER.md) and grammar pack. Run `.venv/bin/python -m unittest -v tests.test_mixed` and confirm all tests run without skips. The fixture follows Java through Kafka to TypeScript and Python in two Git checkouts. Editing a TypeScript endpoint and renaming a Python module must refresh three files, remove the old module and avoid invoking Java and Go again. Editing and deleting hidden Java and Go files must refresh two files and remove two. Nine tables, including call_gaps and excerpts, must match a clean rebuild. Restricting the agent to the orders checkout must hide the other consumer, its evidence and its revision. Hidden call counts, samples and truncation must disappear from `index_status`.

The indexer rejects compiler batches that mix languages or top-level access scopes before resolution. A filesystem regression compares fresh Java and Go reports for visible callers while a sibling folder supplies no declaration, a bodyless declaration or an implementation. All three reports must match for each language. Moving the implementation under the caller’s folder must clear both gaps.
