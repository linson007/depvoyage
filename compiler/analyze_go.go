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
)

type workspace struct {
	fset     *token.FileSet
	files    map[string][]*ast.File
	packages map[string]*types.Package
	info     *types.Info
	output   [][]any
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
	if !ok || !fn.Pos().IsValid() {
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

func (w *workspace) call(node *ast.CallExpr) *types.Func {
	fun := node.Fun
	explicit := false
	switch expr := fun.(type) {
	case *ast.IndexExpr:
		fun, explicit = expr.X, true
	case *ast.IndexListExpr:
		fun, explicit = expr.X, true
	}
	var id *ast.Ident
	switch expr := fun.(type) {
	case *ast.SelectorExpr:
		id = expr.Sel
	case *ast.Ident:
		id = expr
	default:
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

func (w *workspace) emit(site ast.Node, src, kind, dst string) {
	if src == "" || dst == "" || src == dst {
		return
	}
	pos := w.fset.PositionFor(site.Pos(), false)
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

func (w *workspace) visit(fn *ast.FuncDecl) {
	scope := w.fn(w.info.Defs[fn.Name])
	if scope == "" || fn.Body == nil {
		return
	}
	ast.Inspect(fn.Body, func(n ast.Node) bool {
		switch v := n.(type) {
		case *ast.FuncLit:
			return false
		case *ast.CallExpr:
			callee := w.call(v)
			if callee == nil {
				return true
			}
			target := w.fn(callee)
			if target == "" {
				return true
			}
			w.emit(v, scope, "go_calls", target)
			params := callee.Type().(*types.Signature).Params()
			for i, arg := range v.Args {
				if i < params.Len() && params.At(i).Name() != "" {
					w.flow(arg, scope, "value:"+target+":"+params.At(i).Name())
				}
			}
		case *ast.AssignStmt:
			if len(v.Lhs) == 1 && len(v.Rhs) == 1 {
				if id, ok := v.Lhs[0].(*ast.Ident); ok && id.Name != "_" {
					w.flow(v.Rhs[0], scope, "value:"+scope+":"+id.Name)
				}
			}
		case *ast.ReturnStmt:
			if len(v.Results) == 1 {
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
	w := workspace{token.NewFileSet(), map[string][]*ast.File{}, map[string]*types.Package{},
		&types.Info{
			Defs:      map[*ast.Ident]types.Object{},
			Uses:      map[*ast.Ident]types.Object{},
			Instances: map[*ast.Ident]types.Instance{},
		}, [][]any{}}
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
		file, err := parser.ParseFile(w.fset, name, input[name], parser.SkipObjectResolution)
		if err != nil {
			continue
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
			for _, decl := range file.Decls {
				if fn, ok := decl.(*ast.FuncDecl); ok {
					w.visit(fn)
				}
			}
		}
	}
	if err := json.NewEncoder(os.Stdout).Encode(w.output); err != nil {
		panic(err)
	}
}
