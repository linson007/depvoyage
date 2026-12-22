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
	bodies     map[token.Pos]bool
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
	if !ok || !w.bodies[fn.Pos()] {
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

func (w *workspace) flow(expr ast.Expr, scope, dest string) {
	ast.Inspect(expr, func(n ast.Node) bool {
		switch v := n.(type) {
		case *ast.FuncLit:
			return false
		case *ast.Ident:
			if sym, ok := w.info.Uses[v].(*types.Var); ok && !sym.IsField() {
				w.emit(v, "value:"+scope+":"+v.Name, "go_flows", dest)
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

func (w *workspace) visit(root ast.Node, scope string) {
	ast.Inspect(root, func(n ast.Node) bool {
		switch v := n.(type) {
		case *ast.FuncDecl:
			w.visit(v.Type, "")
			if v.Body != nil {
				w.visit(v.Body, w.fn(w.info.Defs[v.Name]))
			}
			return false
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
		case *ast.RangeStmt:
			// A single range variable receives the key, never the map value.
			if id, ok := v.Value.(*ast.Ident); ok && scope != "" && id.Name != "_" {
				if t := w.info.TypeOf(v.X); t != nil {
					if _, ok := t.Underlying().(*types.Map); ok {
						w.flow(v.X, scope, "value:"+scope+":"+id.Name)
					}
				}
			}
		case *ast.AssignStmt:
			if scope != "" && len(v.Lhs) == 1 && len(v.Rhs) == 1 {
				if id, ok := v.Lhs[0].(*ast.Ident); ok && id.Name != "_" {
					w.flow(v.Rhs[0], scope, "value:"+scope+":"+id.Name)
				}
			}
		case *ast.ReturnStmt:
			if scope != "" && len(v.Results) == 1 {
				w.flow(v.Results[0], scope, "return:"+scope)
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
		bodies:     map[token.Pos]bool{},
		unresolved: map[string]*gaps{},
		output:     [][]any{},
		info: &types.Info{
			Types:      map[ast.Expr]types.TypeAndValue{},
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
				w.bodies[fn.Name.Pos()] = true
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
	for _, pkg := range keys {
		for _, file := range w.files[pkg] {
			w.visit(file, "")
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(map[string]any{"edges": w.output, "unresolved": w.unresolved}); err != nil {
		panic(err)
	}
}
