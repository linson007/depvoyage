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

## Implementation

1. The indexer assembles each changed top-level folder's TypeScript files from disk or committed Git blobs. Files in the root form a separate scope. A top-level folder is the retrieval permission boundary. Place each checkout under a common parent if its internal directories need to resolve each other.
2. [The Node helper](../compiler/analyze.cjs) creates an in-memory TypeScript program. It loads the pinned compiler from DepVoyage. Project code, tsconfig plugins and dependencies from the indexed checkout are never executed. Only the supplied files are visible to module resolution.
3. `ts_calls` links caller and resolved declaration. `ts_flows` links simple values to other values or formal parameters. `ts_returns` links a function result to a destination. `ts_controls` links a syntactic guard to a nested action. These facts carry compiler provenance. The checker resolves signatures and symbols. DepVoyage derives control and value relationships from syntax.
4. SQLite stores evidence at the original path and line. A changed signature, renamed export or removed file can invalidate a caller even if the caller has the same digest. Recompiling the affected scope removes obsolete facts inside the same transaction. The refresh count includes files reprocessed for that reason.

The backend is opt-in and supports local .ts files. It omits project-specific path aliases, external library declarations, dynamic dispatch, precise object aliasing and complete control-flow analysis. Scope size affects both peak memory and refresh time. The backend does not claim that the project type-checks or that any path was executed.

Run `.venv/bin/python -m unittest test_compiler -v` to exercise renamed imports, re-exports, unchanged checkouts, rollback, deletion and isolation between folders.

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

Use `python3 -m unittest test_py_links -v` to check aliases, parameter shadowing, changes to the definition, deleted functions and backward slices. The current resolver covers direct calls from a module or a top-level function, simple actual arguments and results used in plain assignments or returns. Dynamic imports, installed packages, arbitrary source roots, nested scopes and polymorphic dispatch remain unresolved. Analyze a parent of checkouts to group a Python package within one top-level folder.
