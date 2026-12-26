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
3. `ts_calls` links caller and resolved declaration. `ts_flows` links simple values to other values or formal parameters. `ts_returns` links a function result to a destination. `ts_controls` links a syntactic guard to a nested action. `ts_http` records a recognized HTTP call with a resolved URL. These facts carry compiler provenance. The separate `ts_workflow` relation infers links for supported workflow patterns. The checker resolves signatures and symbols. DepVoyage derives control and value relationships from syntax.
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

Use `python3 -m unittest tests.test_py_links -v` to check aliases, parameter shadowing, changes to the definition, deleted functions and backward slices. The current resolver covers direct calls from a module, a top-level function or a method of a top-level class, including calls in supported loops, comprehensions and asynchronous expressions. It follows simple actual arguments and results returned directly or assigned directly to one name with or without a type annotation. Calls inside the annotation, nested expressions and unpacking do not supply a direct assignment result edge. Imports can resolve through a unique package path or a supported `src` layout. Dynamic imports, installed packages, arbitrary source roots, nested function definitions and polymorphic dispatch can leave gaps. Analyze a parent of checkouts to group a Python package within one top-level folder.

## Python symbol impact

Refresh indexes older than format 35 before running these queries. Supply an exact path relative to the index root and a function, class or method name. For example, in a checkout containing `shop/client.py` and `shop/api.py`, run the following commands.

```sh
depvoyage --db index.sqlite python_impact shop/client.py Client
depvoyage --db index.sqlite python_impact shop/client.py Client.post
```

The class query includes imported constructor calls, direct `isinstance` and `issubclass` checks with a single imported type, and explicit `from` imports, including aliases, conditional imports and type-checking blocks. The method query finds direct calls with inferred receivers. Function queries can return both imported calls and explicit imports. The tool separates `referencing_files` with resolved uses from `import_only_files`. It also reports `dependency_files` called or type-checked directly by the requested symbol. Inbound `evidence` and outbound `dependencies` each include up to 100 cross-file links with source and definition locations. Check `truncated` before using the file lists. A reference can be unused. An empty list can also mean the symbol is unresolved or outside the visible scope.

`py_receiver` links use imported constructors, simple parameter annotations, single-assignment locals, fields assigned from a supported constructor in `__init__` and context managers whose matching entry method visibly returns its receiver. Both synchronous and asynchronous contexts are supported. The resolver skips decorated classes and methods, repeated bindings and unsupported factories. Annotations can be inaccurate, and dynamic proxies, inheritance and runtime overrides can change dispatch. These inferred links are available to graph traversal and excluded from static-only code slices. They do not imply argument or return-value flow.

## Java method resolution

For a project with a working dependency build, [import a revision-bound scip-java manifest](CONTEXT.md#refresh-compiler-exports-with-git). The Git indexer consumes completed artifacts. The optional [two-project verification](SHADOW.md#compiler-check) builds a provider and client in temporary directories and checks cross-JAR calls. Use the syntax extractors for repositories lacking a build and the local javac helper below for additional source-only resolution.

Add `--java` to `depvoyage index` or `depvoyage-sync` with a JDK 17+ installation available on PATH and the language dependencies installed. It can be combined with `--typescript`. Changing compiler flags rebuilds the extraction index.

The Java parser combines class and method `@Path` values with standard HTTP annotations such as `@GET`. It checks for `jakarta.ws.rs` or `javax.ws.rs` qualification, explicit imports or a single unambiguous wildcard import. A verb on a resource with an unknown path produces an unresolved target. With `--java`, javac also supplies constant strings from the same compilation group, including concatenations. Treat the resulting routes as inferred. Custom verbs, inheritance, subresource locators, runtime registration and deployment prefixes need separate verification.

New SQLite databases store search terms directly under their composite key. Fresh compiler builds create the term lookup index once in the same transaction. Existing indexes retain their original table layout. To measure storage savings, build a separate fresh index with the same flags and revision.

[The Java helper](../depvoyage/compiler/AnalyzeJava.java) calls javac's parse and analyze phases within one top-level folder at a time. Use `--java-modules` to compile conventional `src/<set>/java` trees separately, or repeat `--java-group` to compile selected source sets together. See the [source-set example](PUBLIC_BENCHMARK.md#java-source-sets). It uses an empty project classpath and source path with annotation processing disabled. It does not execute the project's build or generate bytecode. A user with access to an indexed folder can see method names and source references within that folder.

- `java_calls` records a resolved local target. When a class declares multiple methods with the same name, the node includes parameter types to distinguish overloads.
- `java_flows` represents simple arguments, locals and returned variables. `java_returns` connects a return value to a local variable or the caller's return.
- The [public benchmark](PUBLIC_BENCHMARK.md#call-recovery-with-optional-analysis) records pinned call sites. Dynamic dispatch can still select another implementation at runtime.

Missing third-party symbols, generated sources, incompatible language levels and unresolved dependencies can leave gaps. A successful run indicates completion of extraction, not compilation of the application. Compiler diagnostics are suppressed. Method names from syntax extraction can still be less specific than overloaded compiler identifiers. Run `.venv/bin/python -m unittest tests.test_java -v` for the overload and invalidation checks.

## Go package resolution

Add `--go` to the indexer or poller with the Go toolchain on PATH and the optional language packages installed. A parent of checkouts is the preferred root. That arrangement keeps each go.mod file and its subpackages inside the same permission scope.

DepVoyage runs [its own Go helper](../depvoyage/compiler/analyze_go.go) from a temporary directory. It parses the supplied source text and uses go/types with an in-memory importer. The helper compiles against the Go standard library, with module fetching and toolchain downloads disabled. It does not run application code, build the target project, fetch its dependencies or execute go generate. The first invocation may need time to build the helper.

Local calls emit `go_calls`. Named arguments flowing into parameters, simple assignments and single returns use `go_flows` and `go_returns`. A change to go.mod invalidates the associated scope. Run `.venv/bin/python -m unittest tests.test_go -v` to check an aliased package import, argument and result dependencies, unchanged refresh and removal of a path after a module rename.

Go uses static receiver types to resolve local methods, including embedded methods. An interface call has no concrete body in the graph. Ties at the same embedding depth remain unresolved. Pointer receiver selection depends on the method set and whether a value can be addressed. See the [Go tests](../tests/test_go.py) for source cases and refresh coverage.

See the engineering appendix for [go receiver regression cases](REGRESSIONS.md#go-receiver-regression-cases).

With Go 1.18 or later, direct calls such as `Convert[int](n)` and `p.First[int, string](n, label)` use the instantiation recorded by go/types and the function declaration from the snapshot. Call, argument and result edges share the same declaration across type arguments, so paths can combine different instantiations. A bracketed expression alone is insufficient. Indexed function values and calls through variables holding instantiated functions remain unresolved. Type errors can still leave partial checker information.

This subset skips test files and compiler resolution of imports outside the snapshot, including external library and standard-library calls. Syntax extraction can still recognize common HTTP calls. Build tags, workspace replacements and multiple return values need further validation. Go compilation is optional. Ordinary syntax extraction does not require an installed Go toolchain.

## Unresolved Java and Go calls

With `--java` or `--go`, inspect `index_status.java_unresolved_calls` or `index_status.go_unresolved_calls`. Each field is null when disabled or when the index predates support. Refreshing with the compiler enabled rebuilds older extraction data. An enabled compiler with no visible gaps reports zero and an empty sample list.

The indexer checks that each compiler invocation covers one language and one top-level folder. Root files form a separate unit. A sibling folder cannot supply a method body or change a caller’s gap reason, even when the reader can access both folders. Nested directories share permissions within one folder. Java source-set mode can separate their compiler invocations and miss calls across groups. Use separate top-level folders for independently restricted repositories.

Each language follows the TypeScript evidence contract above. The total counts every visited unresolved source site once, including nested calls and repeated calls on one line. Argument and return analysis do not count sites again. Each file retains its first 25 samples in syntax traversal order. Status filters by repository and language before summing counts and taking up to 25 samples in path order. Each report sets `truncated` when its count exceeds the returned sample size. Any truncated visible report also sets the overall flag. Gaps add no edges, parse errors or `unresolved_targets`.

- Java counts method invocations with no declaration in the snapshot. Local overloads use the selected signature. A call to an interface, abstract or native method links to that declaration, and `java_overrides` links each implementation to it. Impact then follows a changed implementation to callers of the interface. This lists every possible implementation, not the one chosen at run time. Missing symbols and methods outside the snapshot, including JDK methods, have `no_declaration`. Constructor calls, method references and synthetic invocations such as implicit `super()` are excluded.
- Go counts calls in parsed non-test files, including package initializers and function literals. Only named function bodies supply caller scopes for graph edges. Direct functions and concrete methods require a local body. Interface methods and bodyless functions have `no_body`. Missing identifiers or selectors have `no_declaration`. Function variables, indexed function values and other indirect calls have `unsupported_declaration`. A bracketed call resolves only when go/types confirms instantiation. Samples can name the base identifier of an indexed expression. Built-ins and conversions recognized by go/types are excluded.

Locations use normalized line endings and one-based UTF-16 columns. Supply the sample's path, line and original file digest to `get_evidence`. Editing that file invalidates the digest. Editing a different declaration can change the result while the caller digest stays the same. Compiler recovery can miss calls or misclassify incomplete code, especially conversions involving unknown types. Counts describe static resolution within the supplied snapshot and cannot establish runtime dispatch.

## Additional Java and Go coverage

See the engineering appendix for [further java and go regression cases](REGRESSIONS.md#further-java-and-go-regression-cases).
