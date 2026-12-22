# How to inspect a dependency slice

A developer changing the warehouse integration might ask which values or decisions can reach the release endpoint. An agent can start with a known URL and trace backward.

```sh
.venv/bin/python engine.py --db demo.sqlite index demo --typescript
.venv/bin/python engine.py --db demo.sqlite code_slice "url:https://wms.example/release" backward
.venv/bin/python engine.py --db demo.sqlite code_slice "value:python:warehouse/release.py.release:event.quantity" forward
```

The first query leads from the HTTP call to the function that sent it, the call inside the confirmation check and the inputs to that call. The second starts from the quantity field and traces candidate downstream effects. Both run entirely against the index.

```mermaid
flowchart TD
    subgraph F["release(event)"]
      A["event.quantity"] --> B["quantity"]
      subgraph G["if event.confirmed"]
        C["release_stock(quantity)"]
      end
      B --> C
    end
    C --> D["release_stock"]
    D --> E["POST to WMS"]
```

## Reading the result

- `evidence` lists code relationships and their locations. Pass the path, line and digest to `get_evidence` to read the indexed excerpt.
- `regions` groups those facts by file, then enclosing code ranges. Each `facts` array contains zero-based positions in `evidence`. A range supplies context. Only the cited lines are evidence.
- This tool excludes configuration, manifest, runtime and Markdown links. Use `expand_node` when you want to cross those boundaries. Use `find_path` when you know both endpoints.

The [PRAXIS paper](https://arxiv.org/pdf/2512.22113) motivates navigating code at several levels. DepVoyage currently uses syntax ranges, including functions and nested branches, and a bounded dependency walk. It does not prove single-entry or single-exit properties, distinguish all paths through a branch or account for every assignment. Source lines can contain multiple expressions. The result is a candidate slice for review.

## Python local values

After refreshing the index, a repeated local write such as `price = price + tax` reads the previous value and defines a new one. Its node ends in `price@line.column` using the target's one-based line and zero-based AST byte offset. Parameters keep their original input nodes. Single writes to non-parameters keep the original name. Start from an effect to find the definitions reaching that use.

A guard ends in `:true` or `:false` after the test line. Input edges cite the test and `controls` edges cite the guarded statement. An `elif` nests under the preceding false guard. After a branch the slice keeps both possible writes, including the incoming value if an arm skips the write.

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

For `rows = [(a, [b])]`, an earlier `for key, part in rows` can leave `part` unread or use it only in direct truth tests, single identity comparisons with `None` or direct calls to unshadowed `len(part)` and `bool(part)`. Both `is` and `is not` qualify in either operand order, including when the comparison result is assigned. A later `for x, [y] in rows` then gets `a` and `b` respectively. This also covers nested tuples and starred captures. Tests inside and between loops preserve guard evidence. The wide regression truth-tests all 256 captures, calls `len` on each inside the loop and `bool` between loops, and checks 512 positional edges per loop.

The live-block traversal classifies each read against its reaching writes, including branches and back edges. A definite replacement before an escape protects the earlier capture. A conditional replacement can still let the capture reach the escape. Lambda parameters and comprehension targets can shadow the name. A comprehension’s first iterable and lambda defaults still read enclosing bindings.

Direct truth tests include conditions in `if`, `while`, assertions and conditional expressions, and operands of `not`. Boolean operands qualify when the result is itself truth-tested. In `if part and expose(part)`, the second read disqualifies the write. In `alias = part or fallback`, the operand can escape. Any live alias, mutation or other escaping read of the capture anywhere in the function forces whole-name flow for the later loop. Chained comparisons, equality checks and identity checks against other values still prevent positional matching. In `if None is not part: expose(part)`, only the comparison read qualifies. A free lambda capture disqualifies every write to that name. Bare references to `locals`, `vars`, `eval` or `exec` also block the exception conservatively. Indirect reflection and external frame access are outside the analysis.

The existing live-block walk marks only the single positional name argument in each qualifying call. The result may be assigned. Backward slices from a builtin guard include the callee and the capture. Forward slices from the capture retain its edge to the guard. The enclosing function’s builtin lookup does not certify calls inside lambdas or comprehensions. Shadowed or indirect calls, extra arguments, keywords, starred arguments and expressions such as `bool(part or fallback)` keep whole-name flow. In `if bool(part) and expose(part)`, the second occurrence still escapes.

Three refresh regressions edit the first loop and restore it. They add `part.clear()`, replace `if part: pass` with `alias = part or order`, or add `expose(part)` under an unchanged `None is not part` guard. A fourth adds and removes a local `bool` binding between `assert len(part)` in the first loop and `if bool(part)` before the second. In each regression both imported results for the second loop disappear and recover. The first loop’s direct result and the original calls and arguments remain. Only the edited caller is extracted on each change. All three states check exact evidence lines and digests, stable sibling evidence and six-table rebuild parity.

In the two-repository refresh test, the first pattern stays `first, [second]` while the second changes from `left, [right]` to `left, right` and back. Only the directly awaited result for `right` disappears and returns. The direct call still supplies `first` and `left`, and the awaited call still supplies `second`. Both calls retain their original lines and assignment-time arguments without duplicate bindings. Each edit extracts only the changed caller. All three states verify caller and helper digests, unchanged sibling evidence and six-table parity with a clean rebuild.

A single symbol-table traversal checks `bool` and `len` independently for each function. A direct call such as `present = bool(rows)` or `assert len(rows)` qualifies only when the function resolves the callee as an implicit global with no module binding. A parameter named `len` still permits `bool(rows)`. If the code calls both on `rows`, shadowing either prevents positional matching. Local writes anywhere in the function (including later assignments and loop targets), captured names, explicit global declarations, module definitions and imports can shadow or disqualify a name. Wildcard imports and missing scope information disqualify both. If symbol-table construction fails, indexing keeps top-level function declarations and skips import resolution for that file.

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
