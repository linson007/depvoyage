// Type-check only in-memory sources. Never import from the host module cache.
package main

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"go/types"
	"os"
	"path"
	"sort"
	"strings"
	"unicode/utf16"
)

type gaps struct {
	Count   int              `json:"count"`
	Samples []map[string]any `json:"samples"`
}

type workspace struct {
	locals     map[*ast.Ident]string
	armUses    map[*ast.Ident]string
	bodies     map[token.Pos]*ast.BlockStmt
	pairs      map[string]bool
	sources    map[string]string
	bareCR     map[string][]int
	unresolved map[string]*gaps
	fset       *token.FileSet
	files      map[string][]*ast.File
	packages   map[string]*types.Package
	info       *types.Info
	output     [][]any
}

func (w *workspace) Import(name string) (*types.Package, error) {
	if pkg, seen := w.packages[name]; seen {
		if pkg == nil {
			return nil, fmt.Errorf("cycle")
		}
		return pkg, nil
	}
	files := w.files[name]
	if len(files) == 0 {
		return nil, fmt.Errorf("outside snapshot")
	}
	w.packages[name] = nil
	cfg := types.Config{Importer: w, Error: func(error) {}}
	pkg, _ := cfg.Check(name, w.fset, files, w.info)
	if pkg == nil {
		return nil, fmt.Errorf("unresolved")
	}
	w.packages[name] = pkg
	return pkg, nil
}

func (w *workspace) fn(obj types.Object) string {
	fn, ok := obj.(*types.Func)
	if !ok || w.bodies[fn.Pos()] == nil {
		return ""
	}
	pos := w.fset.PositionFor(fn.Pos(), false)
	name := fn.Name()
	sig, ok := fn.Type().(*types.Signature)
	if !ok {
		return ""
	}
	if recv := sig.Recv(); recv != nil {
		t := recv.Type()
		if ptr, ok := t.(*types.Pointer); ok {
			t = ptr.Elem()
		}
		if named, ok := t.(*types.Named); ok {
			name = named.Obj().Name() + "." + name
		}
	}
	return "go:" + pos.Filename + "." + name
}

func unparen(expr ast.Expr) ast.Expr {
	for {
		paren, ok := expr.(*ast.ParenExpr)
		if !ok {
			return expr
		}
		expr = paren.X
	}
}

func callIdent(node *ast.CallExpr) (*ast.Ident, bool) {
	fun := unparen(node.Fun)
	indexed := false
	switch expr := fun.(type) {
	case *ast.IndexExpr:
		fun, indexed = unparen(expr.X), true
	case *ast.IndexListExpr:
		fun, indexed = unparen(expr.X), true
	}
	switch expr := fun.(type) {
	case *ast.SelectorExpr:
		return expr.Sel, indexed
	case *ast.Ident:
		return expr, indexed
	}
	return nil, indexed
}

func (w *workspace) call(node *ast.CallExpr) *types.Func {
	id, explicit := callIdent(node)
	if id == nil {
		return nil
	}
	// A single bracket can also index a collection of function values.
	if explicit {
		if _, instantiated := w.info.Instances[id]; !instantiated {
			return nil
		}
	}
	fn, _ := w.info.Uses[id].(*types.Func)
	return fn
}

// Go counts LF only. Excerpts also split at bare CR, including inside comments.
func (w *workspace) evidencePosition(site token.Pos) token.Position {
	pos := w.fset.PositionFor(site, false)
	breaks := w.bareCR[pos.Filename]
	n := sort.SearchInts(breaks, pos.Offset)
	pos.Line += n
	if n > 0 && breaks[n-1] >= pos.Offset-pos.Column+1 {
		pos.Column = pos.Offset - breaks[n-1]
	}
	return pos
}

func (w *workspace) emit(site ast.Node, src, kind, dst string) {
	if src == "" || dst == "" || src == dst {
		return
	}
	pos := w.evidencePosition(site.Pos())
	w.output = append(w.output, []any{pos.Filename, src, kind, dst, pos.Line})
}

func (w *workspace) localName(id *ast.Ident) string {
	if name, ok := w.locals[id]; ok {
		return name
	}
	return id.Name
}

// The guard identifier has no Def. Each clause declares its own variable.
func (w *workspace) caseLocal(clause ast.Stmt) (*types.Var, string) {
	sym, _ := w.info.Implicits[clause].(*types.Var)
	if sym == nil || sym.Name() == "_" {
		return nil, ""
	}
	return sym, fmt.Sprintf("%s@%d", sym.Name(), w.fset.PositionFor(clause.Pos(), false).Offset)
}

type definition struct {
	id    *ast.Ident
	reads []*ast.Ident
}

// Cache false before descending. A back edge rejects the entire forwarding
// cycle, even when another branch supplies two explicit results.
func (w *workspace) resolvePair(fn *types.Func) bool {
	if fn.Type().(*types.Signature).Results().Len() != 2 {
		return false
	}
	scope := w.fn(fn)
	if scope == "" {
		return false
	}
	if eligible, seen := w.pairs[scope]; seen {
		return eligible
	}
	w.pairs[scope] = false
	found, valid := false, true
	ast.Inspect(w.bodies[fn.Pos()], func(n ast.Node) bool {
		if !valid {
			return false
		}
		switch v := n.(type) {
		case *ast.FuncLit:
			return false
		case *ast.ReturnStmt:
			found = true
			valid = len(v.Results) == 2 || (len(v.Results) == 1 && w.pairCall(v.Results[0]) != "")
			return false
		}
		return true
	})
	w.pairs[scope] = found && valid
	return w.pairs[scope]
}

func (w *workspace) pairCall(expr ast.Expr) string {
	call, ok := unparen(expr).(*ast.CallExpr)
	if !ok {
		return ""
	}
	results, _ := w.info.TypeOf(call).(*types.Tuple)
	if fn := w.call(call); fn != nil && results != nil && results.Len() == 2 && w.resolvePair(fn) {
		return w.fn(fn)
	}
	return ""
}

func pairResult(scope string, index int) string {
	return fmt.Sprintf("return:%s:%d", scope, index)
}

type initializer struct {
	names  []*ast.Ident
	values []ast.Expr
	pair   string // Set only for a single eligible two-result call.
}

func (w *workspace) shortInitializer(stmt ast.Stmt) *initializer {
	init, ok := stmt.(*ast.AssignStmt)
	if !ok || init.Tok != token.DEFINE || len(init.Lhs) == 0 {
		return nil
	}
	names := make([]*ast.Ident, len(init.Lhs))
	for i, lhs := range init.Lhs {
		names[i], _ = lhs.(*ast.Ident)
	}
	return w.freshInitializer(names, init.Rhs)
}

func (w *workspace) freshInitializer(names []*ast.Ident, values []ast.Expr) *initializer {
	for _, id := range names {
		if id == nil || id.Name == "_" {
			return nil
		}
		if _, ok := w.info.Defs[id].(*types.Var); !ok {
			return nil
		}
	}
	return w.positionalInitializer(names, values)
}

func (w *workspace) positionalInitializer(names []*ast.Ident, values []ast.Expr) *initializer {
	if len(names) == 2 && len(values) == 1 {
		if target := w.pairCall(values[0]); target != "" {
			return &initializer{names, values, target}
		}
		return nil
	}
	if len(names) != len(values) {
		return nil
	}
	for _, rhs := range values {
		if _, tuple := w.info.TypeOf(rhs).(*types.Tuple); tuple {
			return nil
		}
	}
	return &initializer{names, values, ""}
}

func (w *workspace) bindInitializer(init *initializer, scope string) {
	for i, id := range init.names {
		for _, name := range []string{w.localName(id), w.armUses[id]} {
			if name == "" {
				continue // Superseded before any read.
			}
			dest := "value:" + scope + ":" + name
			if init.pair != "" {
				w.emit(unparen(init.values[0]), pairResult(init.pair, i), "go_returns", dest)
			} else {
				w.flow(init.values[i], scope, dest)
			}
		}
	}
}

// Group reads with the most recent write in each straight-line arm. Reads
// without a preceding arm write (including the guard) stay on the incoming value.
func (w *workspace) writeTargets(stmt ast.Stmt, reassignment func(*ast.AssignStmt) *initializer) (map[*types.Var][][]definition, []*initializer) {
	var pairs []*initializer
	blocks := [][]ast.Stmt{{stmt}}
	if branch, ok := stmt.(*ast.IfStmt); ok {
		other, ok := branch.Else.(*ast.BlockStmt)
		if !ok {
			return nil, nil
		}
		// A fresh binding cannot overwrite an incoming local. Leave the
		// initializer and condition to localWrites' pre-join traversal.
		if branch.Init != nil && w.shortInitializer(branch.Init) == nil {
			return nil, nil
		}
		blocks = [][]ast.Stmt{branch.Body.List, other.List}
	}
	targets := make(map[*types.Var][][]definition)
	for arm, block := range blocks {
		for _, st := range block {
			var ids []*ast.Ident
			var rhs []ast.Expr
			switch a := st.(type) {
			case *ast.AssignStmt:
				rhs = a.Rhs
				if len(a.Lhs) == 2 {
					init := reassignment(a)
					if init == nil {
						return nil, nil
					}
					pairs = append(pairs, init)
					ids = init.names
					break
				}
				if len(a.Lhs) != 1 || len(a.Rhs) != 1 || (a.Tok != token.ASSIGN && a.Tok != token.DEFINE) {
					return nil, nil
				}
				id, _ := a.Lhs[0].(*ast.Ident)
				if id == nil {
					return nil, nil
				}
				ids = []*ast.Ident{id}
			case *ast.ExprStmt:
				if len(blocks) == 1 {
					return nil, nil
				}
				rhs = []ast.Expr{a.X}
			default:
				return nil, nil
			}
			// Single-name self-dependencies still disable pruning. Parallel
			// assignments read every operand before recording either write.
			var single *types.Var
			if len(ids) == 1 {
				single, _ = w.info.ObjectOf(ids[0]).(*types.Var)
			}
			safe := true
			for _, expr := range rhs {
				ast.Inspect(expr, func(n ast.Node) bool {
					if _, closure := n.(*ast.FuncLit); closure && len(blocks) > 1 {
						safe = false
					}
					if read, ok := n.(*ast.Ident); ok {
						sym, _ := w.info.Uses[read].(*types.Var)
						if sym != nil && sym == single {
							safe = false
						}
						if arms := targets[sym]; arms != nil && len(arms[arm]) > 0 {
							last := &arms[arm][len(arms[arm])-1]
							last.reads = append(last.reads, read)
						}
					}
					return safe
				})
				if !safe {
					return nil, nil
				}
			}
			for _, id := range ids {
				target, _ := w.info.ObjectOf(id).(*types.Var)
				if target == nil || id.Name == "_" {
					continue
				}
				if targets[target] == nil {
					targets[target] = make([][]definition, len(blocks))
				}
				arms := targets[target]
				arms[arm] = append(arms[arm], definition{id: id})
			}
		}
	}
	return targets, pairs
}

// Reuse the name if the prior write was unread. If the old value was
// consumed, separate the new value so earlier edges cannot reach later uses.
func (w *workspace) localWrites(body *ast.BlockStmt) (map[*ast.Ident]string, []*initializer) {
	var assignments []*initializer
	type local struct {
		name    string
		pending []*ast.Ident
	}
	// A jump prevents overwrite pruning, but declarations still need distinct names.
	unsafeJump := false
	captured := make(map[*types.Var]bool)
	var outerLiteral *ast.FuncLit
	ast.Inspect(body, func(n ast.Node) bool {
		if branch, ok := n.(*ast.BranchStmt); ok && branch.Tok == token.GOTO {
			unsafeJump = true
		}
		// A closure can observe later writes even when the call site
		// contains no explicit read. Include uses in nested literals.
		switch v := n.(type) {
		case *ast.FuncLit:
			if outerLiteral == nil || v.Pos() >= outerLiteral.End() {
				outerLiteral = v
			}
		case *ast.Ident:
			if outerLiteral != nil && v.Pos() < outerLiteral.End() {
				if sym, ok := w.info.Uses[v].(*types.Var); ok && sym.Pos() < outerLiteral.Pos() {
					captured[sym] = true
				}
			}
		}
		return !unsafeJump
	})
	w.armUses = make(map[*ast.Ident]string)
	names := make(map[*ast.Ident]string)
	claimed := make(map[string]bool)
	values := make(map[*types.Var]*local)
	distinct := func(id *ast.Ident) string {
		return fmt.Sprintf("%s@%d", id.Name, w.fset.PositionFor(id.Pos(), false).Offset)
	}
	// A local declared in the branch itself may shadow an incoming local.
	reassignment := func(a *ast.AssignStmt) *initializer {
		if a.Tok != token.ASSIGN {
			return nil
		}
		left, _ := a.Lhs[0].(*ast.Ident)
		right, _ := a.Lhs[1].(*ast.Ident)
		if left == nil || right == nil || left.Name == "_" || right.Name == "_" {
			return nil
		}
		x, _ := w.info.Uses[left].(*types.Var)
		y, _ := w.info.Uses[right].(*types.Var)
		valid := func(sym *types.Var) bool {
			return sym != nil && !captured[sym] && (values[sym] != nil ||
				(body.Pos() < sym.Pos() && sym.Pos() < a.Pos()))
		}
		if x == y || !valid(x) || !valid(y) {
			return nil
		}
		return w.positionalInitializer([]*ast.Ident{left, right}, a.Rhs)
	}
	// Descend only through standalone braces. Share the reaching writes
	// across blocks: go/types gives shadowing declarations separate keys.
	var process func(ast.Stmt, bool)
	process = func(stmt ast.Stmt, nested bool) {
		if block, ok := stmt.(*ast.BlockStmt); ok {
			for _, child := range block.List {
				process(child, true)
			}
			return
		}
		var targets map[*types.Var][][]definition
		var pairs []*initializer
		branch, _ := stmt.(*ast.IfStmt)
		if !unsafeJump && (!nested || branch == nil) {
			targets, pairs = w.writeTargets(stmt, reassignment)
			assignments = append(assignments, pairs...)
		}
		// Reserve arm-local identifiers before visiting incoming reads.
		for sym, arms := range targets {
			if captured[sym] {
				delete(targets, sym)
				continue
			}
			// Initializer locals end with the if. Their writes never join,
			// even when both arms assign the same variable.
			header := branch != nil && branch.Init != nil &&
				branch.Init.Pos() <= sym.Pos() && sym.Pos() < branch.Init.End()
			if header || (len(arms) == 2 && (len(arms[0]) == 0 || len(arms[1]) == 0)) {
				for _, writes := range arms {
					// Keep one-sided outer writes conservative. An arm-local
					// declaration only needs versions when reassigned.
					if len(pairs) == 0 || (!header && (len(writes) < 2 || w.info.Defs[writes[0].id] != sym)) {
						continue
					}
					for _, def := range writes {
						name := distinct(def.id)
						names[def.id] = name
						for _, read := range def.reads {
							names[read] = name
						}
					}
				}
				delete(targets, sym)
				continue
			}
			if values[sym] == nil && w.info.Defs[arms[0][0].id] == nil {
				delete(targets, sym) // Parameter or package variable.
				continue
			}
			for _, writes := range arms {
				for i, def := range writes {
					names[def.id] = "" // Drop unread superseded writes.
					if len(def.reads) == 0 {
						continue
					}
					name := distinct(def.id)
					if i == len(writes)-1 {
						// A later overwrite may discard the join alone.
						w.armUses[def.id] = name
					} else {
						names[def.id] = name
					}
					for _, read := range def.reads {
						names[read] = name
					}
				}
			}
		}
		// A grouped var spec may be read by the next spec in this statement.
		var fresh *initializer
		ast.Inspect(stmt, func(n ast.Node) bool {
			switch id := n.(type) {
			case *ast.AssignStmt:
				if id == stmt && len(id.Lhs) == 2 {
					fresh = w.shortInitializer(id)
				}
			case *ast.ValueSpec:
				if _, direct := stmt.(*ast.DeclStmt); direct && len(id.Names) == 2 {
					fresh = w.freshInitializer(id.Names, id.Values)
				}
			case *ast.TypeSwitchStmt:
				if guard, ok := id.Assign.(*ast.AssignStmt); ok && len(guard.Lhs) == 1 {
					if ident, ok := guard.Lhs[0].(*ast.Ident); ok {
						names[ident] = "" // Skip ordinary assignment flow for the guard.
					}
				}
			case *ast.CaseClause:
				if sym, name := w.caseLocal(id); sym != nil {
					values[sym] = &local{name: name}
				}
			case *ast.Ident:
				sym, ok := w.info.ObjectOf(id).(*types.Var)
				if !ok || sym.IsField() || id.Name == "_" {
					return true
				}
				if w.info.Defs[id] == sym && sym.Parent() != nil {
					name := id.Name
					_, outer := sym.Parent().Parent().LookupParent(name, id.Pos())
					// LookupParent misses declarations in blocks that have ended.
					if _, shadow := outer.(*types.Var); shadow || claimed[name] {
						name = distinct(id)
					} else {
						claimed[name] = true
					}
					values[sym] = &local{name: name}
				}
				if value := values[sym]; value != nil {
					if _, handled := names[id]; !handled {
						names[id] = value.name
						value.pending = nil
						if fresh != nil && (id == fresh.names[0] || id == fresh.names[1]) {
							value.pending = []*ast.Ident{id}
						}
					}
				}
			}
			return true
		})
		for sym, arms := range targets {
			target := values[sym]
			first := arms[0][0].id
			if target.pending != nil {
				for _, prior := range target.pending {
					names[prior] = ""
				}
			} else if w.info.Defs[first] == nil {
				// Use the if position for a join, leaving assignment offsets
				// available for values consumed only within an arm.
				target.name = fmt.Sprintf("%s@%d", first.Name, w.fset.PositionFor(stmt.Pos(), false).Offset)
			}
			target.pending = nil
			for _, writes := range arms {
				last := writes[len(writes)-1].id
				names[last] = target.name
				target.pending = append(target.pending, last)
			}
		}
	}
	for _, stmt := range body.List {
		process(stmt, false)
	}
	return names, assignments
}

func (w *workspace) flow(expr ast.Expr, scope, dest string) {
	ast.Inspect(expr, func(n ast.Node) bool {
		switch v := n.(type) {
		case *ast.FuncLit:
			return false
		case *ast.Ident:
			if sym, ok := w.info.Uses[v].(*types.Var); ok && !sym.IsField() {
				w.emit(v, "value:"+scope+":"+w.localName(v), "go_flows", dest)
			}
		case *ast.CallExpr:
			if callee := w.call(v); callee != nil {
				if target := w.fn(callee); target != "" {
					w.emit(v, "return:"+target, "go_returns", dest)
				}
			}
			return false
		}
		return true
	})
}

func (w *workspace) gap(call *ast.CallExpr, callee *types.Func) {
	tv := w.info.Types[call.Fun]
	if tv.IsBuiltin() || tv.IsType() {
		return
	}
	pos := w.evidencePosition(call.Pos())
	report := w.unresolved[pos.Filename]
	if report == nil {
		report = &gaps{}
		w.unresolved[pos.Filename] = report
	}
	report.Count++
	if report.Count > 25 {
		return
	}
	var name any
	id, _ := callIdent(call)
	reason := "unsupported_declaration"
	if callee != nil {
		reason = "no_body"
	} else if id != nil && w.info.Uses[id] == nil {
		reason = "no_declaration"
	}
	if id != nil && len(utf16.Encode([]rune(id.Name))) <= 80 {
		name = id.Name
	}
	// Physical byte columns include tabs and ignore //line directives.
	prefix := w.sources[pos.Filename][pos.Offset-pos.Column+1 : pos.Offset]
	report.Samples = append(report.Samples, map[string]any{
		"line": pos.Line, "column": 1 + len(utf16.Encode([]rune(prefix))), "reason": reason, "name": name,
	})
}

// Handle ordinary pairs in blocks, switch and select clauses, but only function-level if initializers.
// Single bindings already flow through the AssignStmt visitor.
func (w *workspace) initializerFlows(stmts []ast.Stmt, scope string, functionBody bool) {
	for _, stmt := range stmts {
		branch, isIf := stmt.(*ast.IfStmt)
		if isIf {
			if !functionBody || branch.Else == nil {
				continue
			}
			stmt = branch.Init
		} else if decl, ok := stmt.(*ast.AssignStmt); !ok || len(decl.Lhs) != 2 {
			continue
		}
		init := w.shortInitializer(stmt)
		if init == nil || len(init.names) == 1 {
			continue
		}
		if isIf && init.pair != "" {
			if _, block := branch.Else.(*ast.BlockStmt); !block {
				continue
			}
		}
		w.bindInitializer(init, scope)
	}
}

func (w *workspace) visit(root ast.Node, scope string) {
	ast.Inspect(root, func(n ast.Node) bool {
		switch v := n.(type) {
		case *ast.FuncDecl:
			w.visit(v.Type, "")
			if v.Body != nil {
				locals, assignments := w.localWrites(v.Body)
				w.locals = locals
				fn := w.fn(w.info.Defs[v.Name])
				if fn != "" {
					// Later statements may have dropped either destination.
					for _, init := range assignments {
						w.bindInitializer(init, fn)
					}
				}
				w.visit(v.Body, fn)
				w.locals = nil
			}
			return false
		case *ast.ValueSpec:
			// Each grouped spec is visited once. The types.Var check excludes constants.
			if scope != "" && len(v.Names) == 2 {
				if init := w.freshInitializer(v.Names, v.Values); init != nil {
					w.bindInitializer(init, scope)
				}
			}
		case *ast.BlockStmt:
			if scope != "" {
				w.initializerFlows(v.List, scope, v == root)
			}
		case *ast.CaseClause:
			if scope != "" {
				w.initializerFlows(v.Body, scope, false)
			}
		case *ast.CommClause:
			if scope != "" {
				w.initializerFlows(v.Body, scope, false)
			}
		case *ast.FuncLit:
			w.visit(v.Type, "")
			w.visit(v.Body, "")
			return false
		case *ast.CallExpr:
			callee := w.call(v)
			if callee == nil {
				w.gap(v, nil)
				return true
			}
			target := w.fn(callee)
			if target == "" {
				w.gap(v, callee)
				return true
			}
			if scope == "" {
				return true
			}
			w.emit(v, scope, "go_calls", target)
			params := callee.Type().(*types.Signature).Params()
			args := v.Args
			// Method expressions take an explicit receiver outside Signature.Params.
			if sel, ok := unparen(v.Fun).(*ast.SelectorExpr); ok && len(args) > 0 {
				if selection := w.info.Selections[sel]; selection != nil && selection.Kind() == types.MethodExpr {
					args = args[1:]
				}
			}
			for i, arg := range args {
				if i < params.Len() && params.At(i).Name() != "" {
					w.flow(arg, scope, "value:"+target+":"+params.At(i).Name())
				}
			}
		case *ast.TypeSwitchStmt:
			if guard, ok := v.Assign.(*ast.AssignStmt); ok && scope != "" && len(guard.Rhs) == 1 {
				for _, clause := range v.Body.List {
					if _, name := w.caseLocal(clause); name != "" {
						w.flow(guard.Rhs[0], scope, "value:"+scope+":"+name)
					}
				}
			}
		case *ast.RangeStmt:
			// A single range variable receives the key, never the map value.
			if id, ok := v.Value.(*ast.Ident); ok && scope != "" && id.Name != "_" {
				if t := w.info.TypeOf(v.X); t != nil {
					if _, ok := t.Underlying().(*types.Map); ok {
						w.flow(v.X, scope, "value:"+scope+":"+w.localName(id))
					}
				}
			}
		case *ast.AssignStmt:
			if scope != "" && len(v.Lhs) == 1 && len(v.Rhs) == 1 {
				if id, ok := v.Lhs[0].(*ast.Ident); ok && id.Name != "_" {
					for _, name := range []string{w.localName(id), w.armUses[id]} {
						if name != "" {
							w.flow(v.Rhs[0], scope, "value:"+scope+":"+name)
						}
					}
				}
			}
		case *ast.ReturnStmt:
			eligible, pair := w.pairs[scope]
			if scope != "" && !pair && len(v.Results) == 1 {
				w.flow(v.Results[0], scope, "return:"+scope)
			} else if eligible && len(v.Results) == 1 {
				call := unparen(v.Results[0])
				target := w.pairCall(call)
				for i := 0; i < 2; i++ {
					w.emit(call, pairResult(target, i), "go_returns", pairResult(scope, i))
				}
			} else if eligible {
				for i, result := range v.Results {
					w.flow(result, scope, pairResult(scope, i))
				}
			}
		}
		return true
	})
}

func main() {
	input := map[string]string{}
	if err := json.NewDecoder(os.Stdin).Decode(&input); err != nil {
		panic(err)
	}
	w := workspace{
		fset:       token.NewFileSet(),
		files:      map[string][]*ast.File{},
		packages:   map[string]*types.Package{},
		sources:    input,
		bareCR:     map[string][]int{},
		bodies:     map[token.Pos]*ast.BlockStmt{},
		pairs:      map[string]bool{},
		unresolved: map[string]*gaps{},
		output:     [][]any{},
		info: &types.Info{
			Types:      map[ast.Expr]types.TypeAndValue{},
			Implicits:  map[ast.Node]types.Object{},
			Defs:       map[*ast.Ident]types.Object{},
			Uses:       map[*ast.Ident]types.Object{},
			Instances:  map[*ast.Ident]types.Instance{},
			Selections: map[*ast.SelectorExpr]*types.Selection{},
		},
	}
	names := []string{}
	modules := map[string]string{}
	for name, src := range input {
		names = append(names, name)
		if path.Base(name) == "go.mod" {
			for _, line := range strings.Split(src, "\n") {
				fields := strings.Fields(line)
				if len(fields) >= 2 && fields[0] == "module" {
					modules[path.Dir(name)] = strings.Trim(fields[1], "\"")
					break
				}
			}
		}
	}
	sort.Strings(names)
	for _, name := range names {
		if !strings.HasSuffix(name, ".go") || strings.HasSuffix(name, "_test.go") {
			continue
		}
		src := input[name]
		file, err := parser.ParseFile(w.fset, name, src, parser.SkipObjectResolution)
		if err != nil {
			continue
		}
		for i := 0; i < len(src); i++ {
			if src[i] == '\r' && (i+1 == len(src) || src[i+1] != '\n') {
				w.bareCR[name] = append(w.bareCR[name], i)
			}
		}
		dir := path.Dir(name)
		pkg := "local/" + dir
		for base := dir; ; base = path.Dir(base) {
			if module, ok := modules[base]; ok {
				relative := strings.TrimPrefix(strings.TrimPrefix(dir, base), "/")
				pkg = path.Join(module, relative)
				break
			}
			if base == "." {
				break
			}
		}
		for _, decl := range file.Decls {
			if fn, ok := decl.(*ast.FuncDecl); ok && fn.Body != nil {
				w.bodies[fn.Name.Pos()] = fn.Body
			}
		}
		w.files[pkg] = append(w.files[pkg], file)
	}
	keys := []string{}
	for pkg := range w.files {
		keys = append(keys, pkg)
	}
	sort.Strings(keys)
	for _, pkg := range keys {
		w.Import(pkg)
	}
	// Classify helpers before visiting callers, independent of package order.
	for _, obj := range w.info.Defs {
		if fn, ok := obj.(*types.Func); ok {
			w.resolvePair(fn)
		}
	}
	for _, pkg := range keys {
		for _, file := range w.files[pkg] {
			w.visit(file, "")
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(map[string]any{"edges": w.output, "unresolved": w.unresolved}); err != nil {
		panic(err)
	}
}
