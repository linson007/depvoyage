# Engineering appendix

The compiler regressions cover scoped call resolution, data flow, evidence and parity between incremental refresh and a clean rebuild. This appendix also includes fixture results from the [public benchmarks](PUBLIC_BENCHMARK.md) and reproduction commands for the [gateway load runs](TEAM.md). Use the [contributor commands](../CONTRIBUTING.md#run-locally) to verify the current checkout.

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
Same-line defaults in functions named `listcomp`, `setcomp`, `dictcomp` and `genexpr` preserve parameter shadowing and unshadowed builtin reads in the compiler regression suite.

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

Run the [Go regression suite](../tests/test_go.py) with `python3 -m unittest tests.test_go -v`. See the [contributor setup](../CONTRIBUTING.md#run-locally) for the Go toolchain and optional parser dependencies.

## Go receiver regression cases

<details>
<summary>Fixture and reproduction details</summary>

For a parameter declared through a same-package type alias, the static receiver type determines the method target. The [Go regression](../tests/test_go.py) changes only the alias from `Retail` to `Rate` (an interface) to `Wholesale`. Each concrete value receiver links the unchanged caller to its own method body, including argument and return flow. The interface call yields one `no_body` sample at the caller and no call or flow edges to either implementation. The resolver does not infer runtime receiver types by enumerating matching methods.

A second regression changes only the field embedded in `Wrapper`. For both `w.Price(units, extra)` and `(Wrapper.Price)(w, units, extra)`, embedding `Retail` or `Wholesale` links directly to the declaring type’s `Price` method. The explicit receiver consumes no parameter slot. Both arguments retain their positions and the result flows back to the caller. Forward and backward paths cite the unchanged caller lines and file digest.

When the field is `Pricing`, an interface embedding `Rate`, each call yields one `no_body` sample with a retrievable excerpt. Neither concrete method receives call, argument or result edges.

When `Wrapper` embeds both `Retail` and `Wholesale` at equal depth, neither `Price` wins. The two-repository regression edits only `shop/rates.go`, starting with `Retail` alone and ending with `Wholesale` alone. During ambiguity both call forms lose their implementation edges and paths in both directions. Each reports one scoped `Price` sample with reason `no_declaration`. A comment containing an emoji puts the calls at UTF-16 column 19 on lines 3 and 6. Both excerpts resolve against the unchanged caller digest. Removing `Retail` clears both gaps and restores paths only to `Wholesale.Price(quantity, tax)`. The test covers direct same-package value embeddings.

For unequal depths, `Intermediate` embeds `Retail` and `Wrapper` embeds `Intermediate`. Adding `Wholesale` directly to `Wrapper` in `shop/rates.go` switches both unchanged callers from `Retail.Price(count, fee)` to `Wholesale.Price(quantity, tax)`. Removing that field restores only `Retail.Price`. In each state, `units` and `extra` reach the first and second parameters respectively. Both results flow back to their callers. The test checks forward and backward paths, digest-backed excerpts on lines 3 and 6, and the absence of stale edges and unresolved shop calls.

Only the shop repository recompiles after each edit. The sibling’s calls, diagnostic and evidence stay unchanged, and neither repository can retrieve the other’s caller evidence. Each state matches a clean eight-table rebuild before and after an unchanged refresh that skips Go compilation. This depth test covers same-package value receivers at depths one and two.

The imported promotion regression uses the local module `example.local/shop`. Only `shop/rates.go` changes as `Wrapper` embeds `pricing.Retail`, `pricing.Pricing`, then `pricing.Wholesale`. Both call forms in `shop/api.go` link exclusively to the selected concrete method in `shop/pricing/rates.go`. Forward and backward paths preserve both argument positions and the returned result. The interface state removes all implementation paths and reports exactly two scoped `no_body` samples on lines 3 and 6 at UTF-16 column 19. The test checks both excerpts against the unchanged caller digest. Switching to `pricing.Wholesale` clears both samples without restoring any retail edges.

Each edit recompiles only the shop module. Unchanged refreshes skip Go compilation. Sibling edges and diagnostics stay identical, cross-scope evidence requests fail in both directions, and all three states match clean rebuilds across eight tables. This fixture covers direct value and interface embeddings within one module.

For a pointer receiver on `*Retail`, the two-repository regression switches the embedded field from `*Retail` to `Retail` and back. The addressable parameter in `w.Price(units, extra)` allows Go to take its address implicitly. That call and `((*Wrapper).Price)(wPtr, units, extra)` resolve throughout. Only embedding `*Retail` puts this method in the method set of the value type `Wrapper`. The factory `makeWrapper()` returns a non-addressable `Wrapper` value, so Go cannot implicitly take its address.

The imported variant declares `(*Retail).Price` in `shop/pricing/rates.go`. Only the field in `shop/rates.go` changes from `*pricing.Retail` to `pricing.Retail` and back. In both variants the inner call to `makeWrapper` resolves throughout. During value embedding, exactly two shop sites lose their `Price` call, argument and return edges. The value method expression `(Wrapper.Price)(w, units, extra)` on line 9 and the outer call in `makeWrapper().Price(units, extra)` on line 13 each yield a scoped `no_declaration` sample at UTF-16 column 19. Both samples point to the start of the call expression after an emoji comment and the return keyword. The tests check the exact lines against the unchanged `shop/api.go` digest. Restoring pointer embedding restores both paths and clears both samples.

On line 17, `makeWrapperPtr().Price(units, extra)` resolves in all three states for both same-package and imported methods. The factory returns `*Wrapper`, whose method set includes the promoted pointer method under either embedding. The tests verify separate calls to the factory and `Retail.Price` against the same caller line and digest. Only `Price` supplies the caller’s return value. The pointer factory adds no diagnostic during value embedding.

Each resolved `Price` call maps `units` to `count` and `extra` to `fee`, excluding explicit receivers. Both variants check paths in both directions and compare the complete set of Go edges from each caller file. The sibling keeps its own method, two diagnostics and evidence. Cross-scope evidence requests fail in both directions. Only the edited repository recompiles. Each snapshot matches a fresh eight-table rebuild and an unchanged refresh skips compilation. These tests cover direct embedding within one module. Cross-module promotion and runtime behavior with a nil embedded pointer remain untested.

Four regressions keep `*Intermediate` and `*Alternate` embedded in `Wrapper` at equal depth. Their `Retail` and `Wholesale` methods are either in the same package or imported from local `pricing`. Before adding a direct method and after removing it, all five `Price` calls are ambiguous. Shop reports five `no_declaration` gaps in `api.go` at UTF-16 column 12 on lines 3, 6 and 17 and column 19 on lines 9 and 13. No implementation has call, argument or return paths.

Adding `func (Wrapper) Price(amount, surcharge int) int` in `shop/rates.go` clears every shop gap. All five sites select only that declaration. Both method expressions exclude the explicit receiver, so every call maps `units` to `amount` and `extra` to `surcharge`.

Adding `func (*Wrapper) Price(amount, surcharge int) int` selects only `Wrapper.Price` in `Bound`, `Pointer` and `TemporaryPtr`. The local parameter in `Bound` is addressable, and the other two sites use `*Wrapper` directly. The value method expression in `Value` requires a method in the method set of `Wrapper`, and the factory result in `Temporary` is unaddressable. These two sites retain `no_declaration` at UTF-16 column 19 on lines 9 and 13. Neither falls back to an embedded method. The three resolved sites map `units` to `amount` and `extra` to `surcharge`. Removing the method clears all three sites’ call and flow edges.

Two more regressions in the same-package and imported layouts keep both ambiguous pointer paths fixed. Only the receiver in `shop/rates.go` changes from `Wrapper` to `*Wrapper` and back. The method identifier `go:shop/rates.go.Wrapper.Price`, parameters and body stay the same. Initially and finally, all five callers select only this method with no gaps. The pointer edit preserves `Bound`, `Pointer` and `TemporaryPtr`. Only `Value` and `Temporary` lose their call, positional argument and return paths. Shop reports exactly two `no_declaration` samples on lines 9 and 13 at UTF-16 column 19. Neither embedded implementation receives any calls or flows.

For both receiver types and package layouts, tests trace arguments and results in both directions. Both factory calls survive all three states. The tests verify caller excerpts and digests, unchanged sibling evidence and diagnostics, and denied evidence access across repositories in both directions. Only shop recompiles on edits. Unchanged refreshes skip Go compilation and every state matches a clean eight-table rebuild.

Two caller-edit regressions keep `Wrapper` embedding `Retail` by value and leave `(*Retail).Price` unchanged in the same package or local `pricing` package. Only line 3 of `shop/api.go` changes. Replacing `w.Price(units, extra)` with `makeWrapper().Price(units, extra)` in `Bound` adds a resolved factory call but loses the outer call, the flows from `units` to `count` and `extra` to `fee`, and the return paths in both directions. Shop gains one `no_declaration` sample at UTF-16 column 12. The two gaps on lines 9 and 13 at column 19 and all other call sites retain their behavior. Restoring `w` restores the method paths and removes the extra factory call and sample.

Two more caller-edit tests start and end with `return makeWrapper().Price(units, extra)` in `Bound`. Both keep value embedding fixed. In the middle state, `local := makeWrapper()` on line 3 makes the result addressable through `local`. The factory call stays on line 3 exactly once in every state. Only the assignment sends its result to `local`. On line 4, `return local.Price(units, extra)` resolves exclusively to `Retail.Price`, with flows from `units` to `count` and `extra` to `fee` and return paths verified in both directions.

Shop starts and ends with three `no_declaration` samples at line 3 (UTF-16 column 12) and lines 9 and 13 (column 19). The local variable removes the first gap and shifts the other two to lines 10 and 14 at column 19. The resolved pointer calls move from lines 6 and 17 to lines 7 and 18. Restoring the inline call removes the assignment and method paths and restores the original evidence.

Two indexed receiver tests change only the parameter of `Bound` in `shop/api.go` from `items []Wrapper` to `items map[int]Wrapper` and back. In both layouts, `Wrapper` embeds the same-package or imported `Retail` by value and `Price` stays on `*Retail`. Line 3 always reads `return items[0].Price(units, extra)`. A slice element is addressable, so the call selects only `Retail.Price`, maps `units` to `count` and `extra` to `fee`, and connects the returns in both traversal directions. A map lookup is non-addressable. Those paths disappear and exactly one `no_declaration` sample appears at UTF-16 column 12 on line 3. The gaps on lines 9 and 13 at column 19 persist, giving shop counts of two, three and two. All other calls and both factory edges stay intact. The unchanged line 3 excerpt rejects the previous file digest after each edit.

Two more tests change only the parameter type in `shop/api.go` from `map[int]Wrapper` to `map[int]*Wrapper` and back, keeping the lookup and value embedding fixed in both layouts. Neither lookup is addressable. The promoted method belongs to the method set of `*Wrapper`, so only the pointer-valued lookup restores the exclusive `Bound` call to `Retail.Price`, both positional flows and both directions of return traversal. Reverting removes all those paths. The line 3 gap at UTF-16 column 12 disappears and returns while lines 9 and 13 retain their gaps at column 19. Scoped `no_declaration` counts are 3, 2 and 3. Other calls and both factory edges persist.

Two tests keep `items map[int]Wrapper` and value embedding fixed for same-package and imported `Retail`. Only `shop/api.go` changes. Copying the lookup into `local := items[0]` on line 3 adds one `go_flows` edge from `items` to `local` and no factory call. The addressable copy lets `local.Price(units, extra)` on line 4 select only `Retail.Price`. The tests verify `units` to `count`, `extra` to `fee` and return paths in both directions. Reverting to the inline lookup removes the assignment and all of these method paths.

Shop reports three, two and three `no_declaration` sites. The line 3 gap at UTF-16 column 12 clears during the edit. The other gaps move from lines 9 and 13 to 10 and 14 at column 19. The resolved pointer calls move from lines 6 and 17 to 7 and 18. Both factory calls persist and all sites return to their original lines on revert. These tests do not evaluate whether the map contains the key.

All six indexed receiver tests verify current caller digests and excerpts, rejection of stale digests, unchanged sibling evidence and diagnostics, and cross-repository evidence denial in both directions. Only shop recompiles on edits. Each state matches a clean eight-table rebuild before and after an unchanged refresh with zero Go compilations. This checks static selection within one module and leaves runtime nil pointer behavior untested.

</details>

## Further Java and Go regression cases

<details>
<summary>Fixture and reproduction details</summary>

With JDK 17+ on PATH, add [`--java`](COMPILER.md#java-method-resolution) for compiler-resolved local calls and value flow.
Add [`--go`](COMPILER.md#go-package-resolution) for local Go package calls, including direct generic calls such as `price.Convert[int](units)`.
All instantiations share the declaration node.
Calls through indexed function values remain unresolved.
In `(T.M)(receiver, value)`, argument flow starts with `value`.

Receiver flow and indirect calls through stored method expressions are unsupported.
In `for _, local := range items`, Go analysis tracks flow from the map expression to the named value variable.
It skips keys, blank destinations and non-map ranges.
This flow does not distinguish individual entries or guarantee an iteration.
In a named function, including nested blocks and the bodies of expression switch, type switch and select clauses, `chosen, spare := first, second` and [eligible two-result calls](REGRESSIONS.md#go-two-result-initializers) such as `chosen, spare := Pair(items)` preserve positions for two fresh, nonblank names.
The same rules apply to local `var chosen, spare = first, second` and `var chosen, spare T = Pair(items)`, with or without an explicit type.

Each specification in a grouped `var` declaration is checked separately.
Package-level declarations, declarations in function literals, uninitialized pairs, comma-ok receives and type assertions, and calls with unsupported result shapes add no positional bindings.
Receive, send and default bodies keep sibling bindings distinct.
Separate expressions use their own lines and direct or forwarded results use the call line.
In a named function body or a sequence of unconditional nested blocks, `a, b = b, a` reads both incoming locals before writing either.

Two distinct nonblank locals can also receive an eligible direct or forwarded two-result call.
Arguments read the incoming values.
Each destination drops unread superseded writes independently.
An outer write survives block exit even when the other destination shadows a local.
This excludes parameters, package variables, captured destinations and functions with `goto`.
A function-body `if` with a block `else` supports the same parallel reads directly in straight-line arms.

When a parallel assignment replaces an `if` initializer local, later reads in that arm use the replacement.
The other arm starts with the original binding.
Each local keeps its incoming flow unless both arms overwrite it before any read of that value.
Reassignments in nested control flow, loops, clauses or function literals, mixed declarations, blank destinations, comma-ok lookups and select communication headers such as `case v, ok := <-ch:` have no positional binding edges.

Header calls and arguments remain visible.
Clause writes are conservative and the analyzer does not predict channel readiness. [Return-swap tests](REGRESSIONS.md#go-two-result-initializers) matched clean rebuilds in all 24 select, 12 local `var` and 12 nested reassignment states.
For single-name assignments in a function body or unconditional nested block, a definite overwrite drops an unread local’s prior input flow.
This includes overwriting an uncaptured local with a function literal.

Earlier reads retain their edges.
Go locals with the same name keep distinct graph nodes even when their scopes never overlap.
In a Go type switch such as `switch x := v.(type)`, each case and default clause gets its own `x` node.
Flow from `v` includes all clauses because the analyzer does not predict which one runs.
Repeated declarations and replacements after a read can produce local names with a byte-offset suffix.
For a function-body `if/else`, Go tracks each arm separately when both overwrite the same local.

The initializer may be absent or use `:=` with one expression per fresh, nonblank name.
In `if x, ok := x, ready; ok && check(x)`, the outer `x` feeds only the inner `x`, and `ready` feeds only `ok`.
The condition and arm assignments refer to the inner bindings.
In `if x, ok := lookup(); ok` with a block alternative, a direct call to a resolved two-result helper can also feed two fresh nonblank names.
Each helper must have a body and at least one return.

Every return outside nested function literals must supply two explicit expressions or forward another eligible call such as `return Pair(input)`.
These forms can mix.
Each forwarding step preserves both positions, so the first feeds only `x` and the second only `ok`.
A forwarding cycle, bare return, indirect or unresolved forwarding call, or other unsupported alternative disables pruning for that branch.
Arms can contain simple single-name assignments, two-name local reassignments, single-name short declarations and expression statements such as calls.

Reads before the first write use the incoming value.
Reads within an arm use its latest write, and only the final writes feed reads after the branch.
Shadowing does not replace an outer local.
Missing alternatives, nested control flow, function literals in arm expressions and self-dependent single-name writes retain conservative dependencies.
Go keeps all writes to locals captured by a function literal, even if the literal never runs.
This can connect overwritten inputs to later reads.

Calls through closure variables remain unresolved.
This analysis skips overwrite pruning in functions containing `goto` and does not track pointer aliases.
Go treats a lone carriage return as whitespace outside comments and literals.
It leaves a `//` comment open even when the evidence viewer shows the following text on a separate line.
Compiler modes are optional and can run together. [Java and Go diagnostics](COMPILER.md#unresolved-java-and-go-calls) resolve calls within each top-level folder.

A method in a sibling checkout can still appear missing even when both checkouts are visible.

</details>

## Python local-value regression cases

<details>
<summary>Fixture and reproduction details</summary>

A simple `while` test sees both the input before the loop and the writes that can reach the next iteration. The analysis groups straight-line statements into blocks and records only the last write per name within each block. For a read before a local write, it searches predecessor blocks back to the nearest write on each path or the function entry. Reads of that name reuse the result within the block until the next write. Graph and write storage scale linearly with statements and loop target names. Many distinct reads can still require repeated graph traversals, and the returned definitions can be large when many writes reach many reads. Each write has one identity across all iterations. For example, a call above `price = next_price` in the loop can read the initial price or a previous iteration’s write. The true guard controls the body.

For `for item in items` and standalone `async for item in items` in async functions, the iterable reads the definitions reaching the header once per loop entry. Reassigning `items` in the body cannot change that read. A successful next-item check defines `item` from the iterable under the true guard, replacing even a parameter or a previous body write. A direct imported call supplying the iterable links its result to the target. This represents a dependency without tracking individual elements. Exhaustion enters the false branch without writing the target. With zero iterations the incoming target survives, otherwise the last iteration’s writes reach exhaustion.

Nested tuples and lists can bind names, including starred names. In `for x, [x, *tail] in fetch(x)`, the call takes the incoming `x`. Each successful iteration writes both occurrences of `x` in source order and then `tail`. Only the second `x` reaches the start of the body. For this dynamic iterable each write gets the same iterable dependencies, true guard and direct imported result link.

In `async for key, [price, *tail] in items`, all three targets depend on the whole iterable. An `await` preserves local definitions. If the body assigns `price = await update(order.next)` and continues, exhaustion can see that write or the incoming price on zero iterations. Another successful iteration resets the target before the body reads it. The analysis does not resolve iterator protocol methods, cancellation or concurrent mutation.

For synchronous loops, when the iterable and every unpacked row are tuple or list literals, each write takes data from its matching expressions across all rows. Nested patterns match recursively. In `for key, [price, *extras, tax] in [(k, [quote(x), a, b, t]), (j, [p, u])]`, only `price` receives the direct result of `quote(x)`, whether local or imported. Only `extras` receives `a` and `b`, and the second row contributes nothing to that capture. The guard still reads the whole iterable and controls every target, including empty captures. A slice can therefore include a sibling input through control edges. The wide regression checks exactly 512 direct input-to-target edges for two rows of 256 distinct inputs each.

A synchronous unpacking loop can also read a local name. Every live path to the header must reach the same plain or annotated assignment of a tuple or list literal. For example,

```python
rows: list = [(key, convert(amount))]
amount = replacement
for k, price in rows:
    use(price)
```

Here the argument of `convert` reads the earlier `amount`. An imported result reaches `price` with evidence at the original call line. Local data and same-file result edges cite the loop header. The guard reads `rows` as a whole. A later assignment to `rows` in the body does not change the iterable evaluated at entry.

The analysis stops at the nearest write on each path. Multiple reaching writes, a path from function entry without a write, or a nonliteral source keep whole-name flow. Except for earlier unpacking headers described below, each load between the assignment and header or inside the body of the collection must be a truth test, a single `is None` or `is not None` check, or the sole argument passed positionally to builtin `len` or `bool`. Tests include `if rows`, `if not rows`, assertions and loop conditions. Boolean operands are safe when the enclosing expression only tests the result. In `alias = flag and rows`, the result can escape. In `if rows and expose(rows)`, the second load also prevents matching. Method calls and indexing (including passing a row elsewhere) keep whole-name flow.

Two sequential synchronous loops can unpack the same named literal independently. The earlier header must read the bare name and unpack every row with a compatible tuple or list pattern. A simple row target, an async header or a mismatched earlier pattern keeps whole-name flow for the later loop. The analysis still checks reaching writes and reads along the earlier body and exit paths. An intervening `expose(rows)` leaves the first loop intact and disables positional matching in the second. Two 256-column rows produce 512 direct positional data edges per loop, 1,024 in total.

For `rows = [(a, [b])]`, an earlier `for key, part in rows` can leave `part` unread or use it only in direct truth tests, single identity comparisons with `None` or direct calls to unshadowed `len(part)` and `bool(part)`. Both `is` and `is not` qualify in either operand order, including when the comparison result is assigned. A later `for x, [y] in rows` then gets `a` and `b` respectively. This also covers nested tuples and starred captures. Tests inside and between loops preserve guard evidence. The wide regression truth-tests all 256 captures, calls `len` on each inside the loop and `bool` between loops both directly and in eager comprehension filters, reads both builtins for each capture in a list element and a later iterable, and checks exactly 512 positional edges per loop.

The live-block traversal classifies each read against its reaching writes, including branches and back edges. A definite replacement before an escape protects the earlier capture. A conditional replacement can still let the capture reach the escape. Lambda parameters and comprehension targets can shadow the name. A comprehension’s first iterable and lambda defaults still read enclosing bindings.

Direct truth tests include conditions in `if`, `while`, assertions and conditional expressions, and operands of `not`. Boolean operands qualify when the result is itself truth-tested. In `if part and expose(part)`, the second read disqualifies the write. In `alias = part or fallback`, the operand can escape. Any live alias, mutation or other escaping read of the capture anywhere in the function forces whole-name flow for the later loop. Chained comparisons, equality checks and identity checks against other values still prevent positional matching. In `if None is not part: expose(part)`, only the comparison read qualifies. A free lambda capture disqualifies every write to that name. Bare references to `locals`, `vars`, `eval` or `exec` also block the exception conservatively. Indirect reflection and external frame access are outside the analysis.

The existing live-block walk marks only the single positional name argument in each qualifying call. The result may be assigned. Backward slices from a builtin guard include the callee and the capture. Forward slices from the capture retain its edge to the guard. Lambda captures remain deferred. Shadowed or indirect calls, extra arguments, keywords, starred arguments and expressions such as `bool(part or fallback)` keep whole-name flow. In `if bool(part) and expose(part)`, the second occurrence still escapes.

For a nested capture, direct builtin reads preserve positions in later iterables and filters of eager comprehensions, list and set elements, and dictionary keys and values. For example, `{len(part): bool(part) for i in items}` preserves both positional data and imported results in the next loop. In `{len(part): expose(part) for i in items}`, the value exposes the capture and the next loop falls back to whole-name flow.

A target named `len` anywhere in that comprehension shadows the builtin even in an earlier filter. A target named `part` hides the capture within the same scope. The first iterable uses enclosing bindings, so `[part for part in expose(part)]` still escapes. A sibling comprehension’s targets do not leak. Function, enclosing and module bindings can hide the builtin. The live-block walk reuses symbol tables and per-occurrence target bindings without walking the tree again for each capture. In `[j for i in items for j in [len for len in range(len(part))]]`, the inner first iterable sees the enclosing builtin. Changing the outer target from `i` to `len` shadows that call. Even a target in the third clause can shadow a call in the second iterable. The exception does not cover deferred reads or reads of the collection itself inside a comprehension.

Inside an async function, eager list, set and dict comprehensions can mix `for` and `async for` in either order. The two unpacking loops over `rows` remain synchronous. Forward and backward slices preserve positional flow across suspension for direct builtin reads in filters, later iterables and results, both inside the first loop and between loops. Guard evidence includes the capture and the enclosing reads, excluding comprehension targets. In `[len async for len in scan(len(part)) for j in items]`, the first iterable still uses the enclosing builtin. Shadowing a called builtin, mutating the capture or passing it to an unknown function loses the later positions. A lambda closing over the capture still defers its read. A mixed async generator expression forces whole-name flow in both loops. These checks model source bindings and do not rule out concurrent mutation during suspension.

In `[[bool async for bool in scan(bool(part))] async for j in stream]`, the inner first iterable runs in the outer comprehension’s scope. The inner target leaves the builtin visible. Changing `j` to `bool` makes the call use the outer target. Only the later loop falls back to whole-name flow. Forward and backward slices check this case between loops and the corresponding `len(part)` case inside the first loop. The guard reads `stream`, `scan` and `part`. It also reads the builtin name only when the outer target leaves it visible.

A later unpacked target also binds the name throughout the outer comprehension. In `[k for i in items if [bool async for bool in scan(bool(part))] async for k, tag in stream]`, only the inner target binds `bool`, so its first iterable still sees the builtin. Changing `tag` to `bool` shadows the builtin even in the earlier filter. Both slice directions verify the guard on line 5 between loops and the analogous `len` guard on line 4 inside the first loop. Either change preserves positional flow on line 3 and gives both targets on line 6 whole-name flow from `rows`. This checks lexical scope only. Reading the outer target before its first assignment can raise `UnboundLocalError` at runtime.

The mixed async wide fixture reads all 256 captures through both builtins in filters, later iterables and results. It checks the exact source, target and loop line for 512 direct positional edges per loop. A nested async list variant checks the same edges with both calls on every capture in the inner first iterable and both names bound by the inner target. Putting that inner list in a filter before an unrelated unpacked async target also retains exactly 512 positional edges per loop.

Three refresh regressions edit the first loop and restore it. They add `part.clear()`, replace `if part: pass` with `alias = part or order`, or add `expose(part)` under an unchanged `None is not part` guard. A fourth adds and removes a local `bool` binding between `assert len(part)` in the first loop and `if bool(part)` before the second. A fifth changes a set comprehension target to `bool` and back while keeping `bool(part)` in its filter and a separate `len(part)` filter inside the loop. A sixth makes the same target change in a dictionary comprehension with `len(part)` as its key and `bool(part)` as its value. A seventh changes the first target to `bool` and back with `(len(part), bool(part))` as the second iterable. An eighth changes `k` to `bool` and back in `{len(part): n async for k in order.stream for n in (bool(part),)}` between loops. The earlier mixed list comprehension keeps its unshadowed filter. A ninth changes the outer `j` to `bool` and back in the nested async example above, leaving the inner target and the earlier nested `len(part)` read unchanged. A tenth changes the later async target from `k, tag` to `k, bool` and back. The nested filter stays unchanged. In each regression both imported results for the second loop disappear and recover. The first loop’s direct result and the original calls and arguments remain. Only the edited caller is extracted on each change. All three states check exact evidence lines and digests, stable sibling evidence and six-table rebuild parity.

In the two-repository refresh test, the first pattern stays `first, [second]` while the second changes from `left, [right]` to `left, right` and back. Only the directly awaited result for `right` disappears and returns. The direct call still supplies `first` and `left`, and the awaited call still supplies `second`. Both calls retain their original lines and assignment-time arguments without duplicate bindings. Each edit extracts only the changed caller. All three states verify caller and helper digests, unchanged sibling evidence and six-table parity with a clean rebuild.

A single symbol-table traversal checks `bool` and `len` independently for each function. A direct call such as `present = bool(rows)` or `assert len(rows)` qualifies only when the function resolves the callee as an implicit global with no module binding. A parameter named `len` still permits `bool(rows)`. If the code calls both on `rows`, shadowing either prevents positional matching. Local writes anywhere in the function (including later assignments and loop targets), captured names, explicit global declarations, module definitions and imports can shadow or disqualify a name. Wildcard imports and missing scope information disqualify both. A default comprehension can share a function’s symbol-table name and line. The lookup excludes synthetic scopes by their implicit `.0` iterator parameter. This relies on CPython’s naming convention for separate comprehension and generator scopes. If symbol-table construction fails, indexing keeps top-level function declarations and skips import resolution for that file.

An unrelated lambda before or inside a loop preserves positional matching. In `lambda rows: rows` the read belongs to the parameter. In `lambda rows=rows: rows` the default reads the enclosing collection and prevents matching between assignment and iteration or inside the body. Any lambda body capturing the collection in the function prevents matching, even if defined before the assignment or never called. This includes calls through shadowed parameters such as `lambda len: len(rows)`. Invocation order is unknown, so captured reads of reassigned locals include the entry value and all live writes. Lambda argument binding and invocation are not resolved.

Synchronous list, set and dict comprehensions preserve positional matching before or inside a loop when they leave the collection alone. In `[rows.value for rows in items if enabled]`, the iterable and filter read the enclosing values of `items` and `enabled`. The target and its attribute stay local. All clauses share the comprehension targets, including unpacked names. Only the first iterable runs in the enclosing scope. In `[rows for rows in rows]`, that first iterable reads the outer collection and prevents matching. So do filters that expose the collection, mutations and calls such as `[len(rows) for len in callbacks]`.

Slices include outer reads from the first iterable, later clauses, filters and result expressions. They omit comprehension-local bindings from surrounding data, same-file call and return edges. There are no separate per-item nodes or filter guards. A comprehension inside a lambda still triggers conservative merging.

For eager list, set and dict comprehensions with supported name patterns, imported functions and module-qualified calls resolve in filters, later iterables and results as well as the first iterable. In `out = [m.convert(value=total) for item in rows if valid(item)]`, both calls have evidence at their own lines. Only `convert` supplies a `py_result` to `out`. Its keyword argument follows the reaching writes to `total`. The local `item` supplies no cross-file argument. The same exclusion applies to attributes rooted at a local target and to targets captured from an enclosing comprehension.

In async functions, clauses can mix `for` and `async for` in either order. Suspension preserves the reaching local bindings. For example, in `out = [await m.convert(value=total) async for row in rows if await valid(row)]`, the filter and element both resolve imports. Only the element supplies the collection result. A later reassignment of `total` affects subsequent reads. The analysis does not model concurrent mutation of referenced objects or cancellation.

Direct and directly awaited element, dict key and dict value calls link to a single plain or annotated name assignment or to the returning function. Filters, iterables and calls buried in larger expressions do not supply collection result links. Unsupported targets retain first-iterable-only import traversal. In both synchronous and mixed async fixtures, a two-repository test replaces the unpacked targets with the function and module aliases and then restores them. The edited caller alone refreshes. Both directional slices lose and recover the imported bindings, sibling evidence and digests stay unchanged, and all six tables match a clean rebuild after each edit.

Reads of the collection in nested scopes, aliases, qualified calls, starred arguments, keywords and extra arguments retain whole-name flow. Each load matters. In `bool(rows) and expose(rows)` the second load can escape. The analysis does not model reflective access or runtime replacement of builtins. With both calls before and inside the loop and an unrelated list comprehension before it, the two 256-column named rows yield exactly 512 positional data edges, counted separately from edges into the collection and guard.

In the two-repository fixture, adding a module binding for either builtin, changing an unrelated lambda to capture `rows` or changing a comprehension filter from `if v` to `if expose(rows)` removes the imported `py_result` binding. Undoing each edit restores it to the same unpacked target. Only the edited caller is reindexed. Call and argument evidence stays on the original line with the updated caller digest. Sibling evidence and digests stay unchanged, and all six tables match a clean rebuild.

Inside an async function, both `for` and `async for` bind a directly awaited imported factory to every supported target. In `async for x, [x, *tail] in await fetch(x, rate=rate)`, the arguments read the incoming values once. All three writes receive `py_result` evidence at the factory call line. The body sees the second `x`, while exhaustion also admits the incoming `x` if the loop never runs.

Inside an async function, a synchronous unpacking loop also accepts a directly awaited imported call at a matched row position. In `for x, [x, *tail] in [(await first(a), [await second(b), await third(c)])]`, the calls supply the first write to `x`, the second write to `x` and the starred capture respectively. The guard still reads the whole iterable. The same matching applies to a safely reaching named literal. Arguments use the definitions at collection construction and evidence cites the call line, even when `await` appears on an earlier line.

In `wrap(await fetch(x))` and `await wrap(fetch(x))`, the inner factory retains call and argument evidence but supplies no loop result. Literal rows in `async for` and collections that may escape have no positional results. The analysis does not check the runtime iteration protocol.

An unknown row, a starred expansion at a matched sequence level or any incompatible arity restores whole-iterable local flow for all targets. Imported result bindings cover direct and directly awaited calls supplying a matched expression or the entire iterable. They do not infer results inside arbitrary expressions or partially matched rows. The analysis does not model partial writes on unpacking failure. It merges rows and keeps the zero-iteration path even for nonempty literals.

Fallthrough and `continue` send the current writes back to the innermost loop test or next-item check. A false test, including on the first check, enters the `else` suite under the false guard. A `break` skips that suite and goes directly to the statement after the loop. If the suite always replaces `price`, a later read sees that replacement and any writes reaching a break. The initial price cannot reach that read via zero iterations. Within an inner loop’s `else`, a break or continue targets the enclosing loop. Statements cut off by these jumps emit no local edges or imported-call bindings.

The `while`, `for` and `async for` refresh regressions use matching `api.py` and `money.py` modules in two folders. Adding a continue before an imported conversion refreshes only the edited caller and removes its call, argument and result links. Removing the continue restores the original evidence, including lines and digests. Both edits preserve sibling evidence and match a clean six-table rebuild. A separate edit replaces a nested pattern and removes all obsolete result bindings. Swapping a call and a value between literal positions refreshes one caller and moves the result binding to the new write site. For a named literal, a second edit introduces a competing assignment and removes the positional result. Changing a safe read to an escape removes the positional result and reverting restores it. Adding a module assignment to `len` in one caller also removes the positional result, and deleting the assignment restores it. The imported call and argument bindings retain their original line throughout. Each edit reindexes one caller. The sibling slice retains its original evidence and digests. Files, edges, bindings, regions, excerpts and words match a clean rebuild.

Nested `if` arms contribute only when they fall through. A `return` or `raise` ends that path, including at a loop back edge. If both arms exit, subsequent statements in that block emit no edges or imported-call bindings. Return inputs remain visible at the function node and exception inputs at `raise:<function node>:<line>`. Directional code slices separate returned values from calls made by the same function. Simple imported arguments and assigned results use the same reaching definitions as local edges.

For direct calls to same-file top-level functions, a guard on `send()` reaches the effects of `send` even with no arguments. A backward slice from those effects includes the caller’s guard and argument inputs. A value used only in a return can reach a later call through `send(prepare())` without reaching effects inside `prepare`. The index distinguishes these roles internally and reports the usual `controls`, `flows_to` and `returns_to` evidence. Refresh older indexes to pick up the distinction.

Same-file arguments attach to the whole callee. Even an unused argument can therefore appear in a slice for any of its effects. This analysis covers simple name assignments (including annotated writes), expressions, assertions, pass, returns, raises, nested if statements and `while`, `for` and `async for` loops with break, continue and else. The whole function falls back to scope-wide merging without exit pruning for unsupported constructs such as attribute or subscript targets anywhere in a loop pattern, starred targets other than names, try blocks, attribute writes, ordinary unpacking assignments, augmented assignments, nested function definitions, assignment expressions, generator expressions and comprehensions inside lambdas. Tests are not evaluated or correlated. Implicit exceptions, unbound locals and iteration counts are not modeled. Shared callees and endpoints can still combine multiple call sites.

</details>

## Python extraction regression cases

<details>
<summary>Fixture and reproduction details</summary>

**Python** uses AST matching for app/router routes, requests/httpx/client calls, topic publish/subscribe conventions, direct calls to same-file top-level functions, [scoped import bindings](COMPILER.md#python-imports-and-argument-flow), simple assignments, returns and enclosing if conditions.
Imported call results link to a single name in plain or annotated assignments when the call supplies the entire right-hand side.

For [simple local reassignments](SLICES.md#python-local-values), reads follow reaching writes through nested branches, while loops and both synchronous and async for loops with names or nested tuple and list patterns of names, including starred names.
Synchronous unpacking matches compatible literal rows by position, including a single reaching local literal assignment when intervening and body reads of the collection are limited to truth tests, identity checks against `None` and direct, unshadowed builtin `len(rows)` or `bool(rows)` calls in the same function scope.

A prior synchronous loop can also unpack the same name if every row matches and any intact nested list or tuple captures are unread or used only in those same safe tests and builtin calls.
Direct unshadowed `len(part)` and `bool(part)` reads of a nested capture also qualify in eager list, set and dict filters.
Targets across all clauses can shadow either name outside the first iterable.
Mutation, escape or deferred capture prevents matching.

Inside async functions, directly awaited imported calls in these rows supply only the matched writes.
Wrapping the await or using literal rows in `async for` prevents positional results.
Unrelated eager list, set and dict comprehensions preserve matching.
In async functions, synchronous and async clauses can mix.
Outer local reads follow reaching writes across suspension points.
Their first iterable reads the enclosing scope and their targets stay local.

Imported calls resolve in filters, later iterables and results.
Local assignments inside nested functions, lambdas and classes leave sibling comprehension imports visible.
An enclosing assignment can hide an import even if it follows the call.
Direct and directly awaited element, key and value calls link to assigned or returned collections.
Positional and keyword arguments exclude local targets and their attributes.
Generator expressions and comprehensions inside lambdas trigger scope-wide merging.

Unrelated lambda reads and reads of lambda parameters preserve matching.
Capturing the collection prevents it.
Only lambdas in the function body can capture later local writes.
Lambdas in function defaults and decorators use the enclosing scope, whose bindings are not fully resolved.
HTTP and messaging methods on lambda parameters follow the same syntax rules as other receivers.
These matches do not establish the receiver type or whether the lambda runs.

A direct imported iterable call links its whole result to each name.
Continue returns to the loop test or next-item check and break skips the loop’s else suite.
Returns and raises end a path.
Functions with attribute or subscript loop targets or try blocks use scope-wide merging.
Lambda parameters still shadow same-file function names in these cases.
True and false guards cite the same test and separate effects.
Same-file call guards and arguments reach all callee effects, even for unused arguments.

Dynamic dispatch, precise argument binding and complete control flow are outside coverage.

</details>

## Standard public-project baseline results

<details>
<summary>Fixture and reproduction details</summary>

One local run on macOS with Python 3.13.15 and optional language grammars. File counts include files with errors. Unsupported extensions and skipped directories are outside these counts. Timings exclude downloads and vary with machine load.

| Project | File records | File errors | Cold index | Unchanged refresh |
| --- | ---: | ---: | ---: | ---: |
| Online Boutique | 91 | 0 | 324 ms | 7 ms |
| OpenTelemetry Astronomy Shop | 192 | 3 | 803 ms | 15 ms |
| Sock Shop orders, payment and shipping | 80 | 0 | 125 ms | 20 ms |
| Spring PetClinic Microservices | 74 | 0 | 69 ms | 9 ms |
| Saleor | 4,433 | 0 | 45.13 s | 8 ms |
| Medusa | 9,317 | 3 | 15.54 s | 17 ms |
| Apache Kafka | 6,706 | 3 | 19.66 s | 16 ms |
| **Total** | **20,893** | **9** | | |

Every unchanged refresh reindexed and removed zero files. The parser reported syntax errors in three Astronomy Shop styled TypeScript files, three Medusa TypeScript files and three Kafka Java archetype templates. The standard index recovered one of the 18 selected calls, Saleor's order cancellation event.

</details>

## Gateway grant revocation and audit workload

<details>
<summary>Fixture and reproduction details</summary>

With `--rotate-grants`, the harness replaces the issuer policy atomically before each round, moves users between team grants and removes every tenth subject on a rotating basis. The same signed tokens are reused. Revoked subjects must receive an access denial. Permitted users must see evidence from their new team. The harness reconciles both outcomes against the audit log.

</details>

## Synchronized gateway run commands

<details>
<summary>Fixture and reproduction details</summary>

```sh
python -m benchmarks.benchmark_team --users 550 --clients 48 --teams 55 --mixed --extra 180 --rotate-grants --duration 600 --interval 5
python -m benchmarks.benchmark_team --users 550 --clients 550 --teams 55 --mixed --extra 180 --rotate-grants --duration 30 --interval 5
python -m benchmarks.benchmark_team --users 550 --clients 550 --teams 55 --mixed --extra 180 --rotate-grants --synchronize --duration 180 --interval 5
```

</details>
