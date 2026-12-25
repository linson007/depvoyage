# What a compiler adds

Two files may both export a function called `lookup`. A caller may import either under the local name `checkStatus`. Searching for names cannot determine which one was called. The optional TypeScript backend asks the type checker for the declaration that supplies the resolved signature.

```mermaid
flowchart LR
  A["listener.ts · listen"] -->|calls checkStatus| B["status.ts · lookup"]
  B --> C["Carrier check endpoint"]
  D["state parameter"] --> E["state equals pending"]
  E -->|controls| C
```

Run the [compiler example](../README.md#resolve-typescript-calls-across-files) and inspect the path. The import alias in [listener.ts](../demo/shipping/listener.ts) points to [status.ts](../demo/shipping/status.ts). A static HTTP match alone would reveal the second endpoint without connecting it to the listener.

## Compiler or provider?

In the [provider benchmark](PROVIDERS.md#check-the-compiler-baseline), the native TypeScript checker and Graphify both resolve `listen` to `lookup`. With both enabled, `explore_dependencies` shows one `calls` relationship with separate `ts_calls` and `calls` citations. Inspect the native source line with `get_evidence` and the imported record with `provider_evidence`. A second citation helps trace the source of the result. It does not prove the code ran.

Choose the compiler when you need local argument or return flow. Import an existing provider export when you need its relationships or corroborating citations. Keep using `find_path` for the native graph alone.

## Implementation

1. The indexer assembles each changed top-level folder's TypeScript files from disk or committed Git blobs. Files in the root form a separate scope. A top-level folder is the retrieval permission boundary. Place each checkout under a common parent if its internal directories need to resolve each other.
2. [The Node helper](../depvoyage/compiler/analyze.cjs) creates an in-memory TypeScript program. It loads the pinned compiler from DepVoyage. Project code, tsconfig plugins and dependencies from the indexed checkout are never executed. Only the supplied files are visible to module resolution.
3. `ts_calls` links caller and resolved declaration. `ts_flows` links simple values to other values or formal parameters. `ts_returns` links a function result to a destination. `ts_controls` links a syntactic guard to a nested action. These facts carry compiler provenance. The checker resolves signatures and symbols. DepVoyage derives control and value relationships from syntax.
4. SQLite stores evidence at the original path and line. A changed signature, renamed export or removed file can invalidate a caller even if the caller has the same digest. Recompiling the affected scope removes obsolete facts inside the same transaction. The refresh count includes files reprocessed for that reason.

The backend is opt-in and supports local .ts files. It omits project-specific path aliases, external library declarations, dynamic dispatch, precise object aliasing and complete control-flow analysis. Scope size affects both peak memory and refresh time. The backend does not claim that the project type-checks or that any path was executed.

Run `.venv/bin/python -m unittest tests.test_compiler -v` to exercise renamed imports, re-exports, unchanged checkouts, rollback, deletion and isolation between folders.

## Unresolved TypeScript calls

After indexing with `--typescript`, inspect `index_status.typescript_unresolved_calls`. Disabled or older indexes return null. The count covers visited call expressions in visible non-declaration files for which the checker and extractor could not select a supported local body. These diagnostics add no graph edges and do not affect parse errors or `unresolved_targets`. An HTTP edge can coexist with a missing local implementation.

Each file stores a count and up to 25 samples in traversal order. Status returns at most 25 across visible files ordered by path, with `truncated` set when more sites exist. A sample gives a one-based starting line and UTF-16 column, plus the final identifier when available and at most 80 UTF-16 units long. Computed calls can have a null name. Use `path`, `line` and `digest` with `get_evidence` to retrieve the indexed line. Excerpts are untrusted and stop at 400 characters, so long or multiline expressions may be incomplete.

- `no_declaration` means the selected signature lacks a declaration, common for missing imports or dynamic values.
- `no_body` includes ambient declarations and overload signatures.
- `unsupported_declaration` includes inline function expressions outside the supported declaration forms.

These are resolution gaps. They can include valid library calls because the snapshot omits standard and installed libraries. Constructors using `new` and tagged templates are outside this check. A selected body does not guarantee runtime dispatch or successful type checking.

## Python imports and argument flow

Python uses the standard library's AST and compiler symbol tables. For a module-level import such as `from .money import convert as normalize`, the caller and definition each contribute a row to the indexed bindings table. A lookup joins them on a scoped module name and function name. Positional arguments use numeric slots and keyword arguments use named slots. The lookup excludes an imported name shadowed by a local parameter.

```mermaid
flowchart LR
    A["refund(total)"] -->|py_calls| B["money.convert(value)"]
    C["total"] -->|py_argument| D["value"]
    B -->|py_result| E["amount"]
    E --> F["Billing API"]
```

The join happens only when the relevant node is visited. Removing the definition removes the call from the next query even when the caller's Git blob is unchanged. The evidence includes a `definition` object for checking the other side with `get_evidence`. Folder filters apply to both rows.

Use `python3 -m unittest tests.test_py_links -v` to check aliases, parameter shadowing, changes to the definition, deleted functions and backward slices. The current resolver covers direct calls from a module or a top-level function, simple actual arguments and results returned directly or assigned directly to one name with or without a type annotation. Calls inside the annotation, nested expressions and unpacking do not supply a direct assignment result edge. Dynamic imports, installed packages, arbitrary source roots, nested scopes and polymorphic dispatch remain unresolved. Analyze a parent of checkouts to group a Python package within one top-level folder.

## Python symbol impact

Reindex with format 35 before using the new bindings. Supply an exact path relative to the index root and a function, class or method name. For example, in a checkout containing `shop/client.py` and `shop/api.py`, run the following commands.

```sh
depvoyage --db index.sqlite python_impact shop/client.py Client
depvoyage --db index.sqlite python_impact shop/client.py Client.post
```

The class query includes imported constructor calls, direct `isinstance` and `issubclass` checks with a single imported type, and explicit `from` imports, including aliases, conditional imports and type-checking blocks. The method query finds direct calls with inferred receivers. Function queries can return both imported calls and explicit imports. The tool separates `referencing_files` with resolved uses from `import_only_files`. It also reports `dependency_files` called or type-checked directly by the requested symbol. Inbound `evidence` and outbound `dependencies` each include up to 100 cross-file links with source and definition locations. Check `truncated` before using the file lists. A reference can be unused. An empty list can also mean the symbol is unresolved or outside the visible scope.

`py_receiver` links use imported constructors, simple parameter annotations, single-assignment locals and context managers whose matching entry method visibly returns its receiver. Both synchronous and asynchronous contexts are supported. The resolver skips decorated classes and methods, repeated bindings and unsupported factories. Annotations can be inaccurate, and dynamic proxies, inheritance and runtime overrides can change dispatch. These inferred links are available to graph traversal and excluded from static-only code slices. They do not imply argument or return-value flow.

## Java method resolution

Add `--java` to `depvoyage index` or `depvoyage-sync` with a JDK 17+ installation available on PATH and the language dependencies installed. It can be combined with `--typescript`. Changing compiler flags rebuilds the extraction index.

[The Java helper](../depvoyage/compiler/AnalyzeJava.java) calls javac's parse and analyze phases on a snapshot of one top-level folder. It uses an empty project classpath and source path with annotation processing disabled. It does not execute the project's build or generate bytecode. A user with access to an indexed folder can see method names and source references within that folder.

- `java_calls` records a resolved local target. When a class declares multiple methods with the same name, the node includes parameter types to distinguish overloads.
- `java_flows` represents simple arguments, locals and returned variables. `java_returns` connects a return value to a local variable or the caller's return.
- On the pinned PetClinic server, the owner lookup controller links to the local ClinicService.findOwnerById declaration. Dynamic dispatch can still select another implementation at runtime.

Missing third-party symbols, generated sources, incompatible language levels and unresolved dependencies can leave gaps. A successful run indicates completion of extraction, not compilation of the application. Compiler diagnostics are suppressed. Method names from syntax extraction can still be less specific than overloaded compiler identifiers. Run `.venv/bin/python -m unittest tests.test_java -v` for the overload and invalidation checks.

## Go package resolution

Add `--go` to the indexer or poller with the Go toolchain on PATH and the optional language packages installed. A parent of checkouts is the preferred root. That arrangement keeps each go.mod file and its subpackages inside the same permission scope.

DepVoyage runs [its own Go helper](../depvoyage/compiler/analyze_go.go) from a temporary directory. It parses the supplied source text and uses go/types with an in-memory importer. The helper compiles against the Go standard library, with module fetching and toolchain downloads disabled. It does not run application code, build the target project, fetch its dependencies or execute go generate. The first invocation may need time to build the helper.

Local calls emit `go_calls`. Named arguments flowing into parameters, simple assignments and single returns use `go_flows` and `go_returns`. A change to go.mod invalidates the associated scope. Run `.venv/bin/python -m unittest tests.test_go -v` to check an aliased package import, argument and result dependencies, unchanged refresh and removal of a path after a module rename.

Go uses static receiver types to resolve local methods, including embedded methods. An interface call has no concrete body in the graph. Ties at the same embedding depth remain unresolved. Pointer receiver selection depends on the method set and whether a value can be addressed. See the [Go tests](../tests/test_go.py) for source cases and refresh coverage.

<details>
<summary>Engineering appendix · Go receiver regression cases</summary>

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

With Go 1.18 or later, direct calls such as `Convert[int](n)` and `p.First[int, string](n, label)` use the instantiation recorded by go/types and the function declaration from the snapshot. Call, argument and result edges share the same declaration across type arguments, so paths can combine different instantiations. A bracketed expression alone is insufficient. Indexed function values and calls through variables holding instantiated functions remain unresolved. Type errors can still leave partial checker information.

This subset skips test files and compiler resolution of imports outside the snapshot, including external library and standard-library calls. Syntax extraction can still recognize common HTTP calls. Build tags, workspace replacements and multiple return values need further validation. Go compilation is optional. Ordinary syntax extraction does not require an installed Go toolchain.

## Unresolved Java and Go calls

With `--java` or `--go`, inspect `index_status.java_unresolved_calls` or `index_status.go_unresolved_calls`. Each field is null when disabled or when the index predates support. Refreshing with the compiler enabled rebuilds older extraction data. An enabled compiler with no visible gaps reports zero and an empty sample list.

The indexer checks that each compiler invocation covers one language and one top-level folder. Root files form a separate unit. A sibling folder cannot supply a method body or change a caller’s gap reason, even when the reader can access both folders. Nested directories within one folder share resolution and permissions. Use separate top-level folders for independently restricted repositories.

Each language follows the TypeScript evidence contract above. The total counts every visited unresolved source site once, including nested calls and repeated calls on one line. Argument and return analysis do not count sites again. Each file retains its first 25 samples in syntax traversal order. Status filters by repository and language before summing counts and taking up to 25 samples in path order. Each report sets `truncated` when its count exceeds the returned sample size. Any truncated visible report also sets the overall flag. Gaps add no edges, parse errors or `unresolved_targets`.

- Java counts method invocations with no declaration in the snapshot. Local overloads use the selected signature. A call to an interface, abstract or native method links to that declaration, and `java_overrides` links each implementation to it. Impact then follows a changed implementation to callers of the interface. This lists every possible implementation, not the one chosen at run time. Missing symbols and methods outside the snapshot, including JDK methods, have `no_declaration`. Constructor calls, method references and synthetic invocations such as implicit `super()` are excluded.
- Go counts calls in parsed non-test files, including package initializers and function literals. Only named function bodies supply caller scopes for graph edges. Direct functions and concrete methods require a local body. Interface methods and bodyless functions have `no_body`. Missing identifiers or selectors have `no_declaration`. Function variables, indexed function values and other indirect calls have `unsupported_declaration`. A bracketed call resolves only when go/types confirms instantiation. Samples can name the base identifier of an indexed expression. Built-ins and conversions recognized by go/types are excluded.

Locations use normalized line endings and one-based UTF-16 columns. Supply the sample's path, line and original file digest to `get_evidence`. Editing that file invalidates the digest. Editing a different declaration can change the result while the caller digest stays the same. Compiler recovery can miss calls or misclassify incomplete code, especially conversions involving unknown types. Counts describe static resolution within the supplied snapshot and cannot establish runtime dispatch.

## Additional Java and Go coverage

<details>
<summary>Resolution, reassignments and analysis limits</summary>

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
