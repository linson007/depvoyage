import com.sun.source.tree.*;
import com.sun.source.util.*;
import java.io.*;
import java.net.URI;
import java.nio.charset.StandardCharsets;
import java.util.*;
import javax.lang.model.element.*;
import javax.lang.model.type.TypeMirror;
import javax.lang.model.util.*;
import javax.tools.*;

/** In-memory javac attribution. Never generate class files or run processors. */
class AnalyzeJava extends TreePathScanner<Void, Void> {
    private final Trees trees;
    private final Types types;
    private final Elements elements;
    private final Map<URI, String> names;
    // Attribution finishes before scanning. Cache positive and missing declarations
    // only for this JavacTask, keyed by compiler identity to preserve overloads.
    private final Map<ExecutableElement, String> methods = new IdentityHashMap<>();
    private ExecutableElement current;
    private int gaps;

    AnalyzeJava(JavacTask task, Map<URI, String> names) {
        this.trees = Trees.instance(task);
        this.types = task.getTypes();
        this.elements = task.getElements();
        this.names = names;
    }

    static class Source extends SimpleJavaFileObject {
        final String body;
        Source(String path, String body) throws Exception {
            super(new URI("memory", null, "/" + path, null), Kind.SOURCE);
            this.body = body;
        }
        public CharSequence getCharContent(boolean ignoreErrors) { return body; }
    }

    static String encode(String s) {
        return Base64.getEncoder().encodeToString(s.getBytes(StandardCharsets.UTF_8));
    }

    static String decode(String s) {
        return new String(Base64.getDecoder().decode(s), StandardCharsets.UTF_8);
    }

    String method(ExecutableElement fn) {
        if (fn == null || fn.getKind() != ElementKind.METHOD) return null;
        if (!methods.containsKey(fn)) methods.put(fn, resolveMethod(fn));
        return methods.get(fn);
    }

    private String resolveMethod(ExecutableElement fn) {
        TreePath path = trees.getPath(fn);
        // An interface method has no body, but callers and implementations still meet there.
        if (path == null || !(path.getLeaf() instanceof MethodTree)) return null;
        String file = names.get(path.getCompilationUnit().getSourceFile().toUri());
        if (file == null) return null;
        Element owner = fn.getEnclosingElement();
        ArrayDeque<String> parts = new ArrayDeque<>();
        for (Element t = owner; t instanceof TypeElement; t = t.getEnclosingElement())
            parts.addFirst(t.getSimpleName().toString());
        String key = "java:" + file + "." + String.join(".", parts) + "." + fn.getSimpleName();
        long overloads = owner.getEnclosedElements().stream().filter(
            e -> e.getKind() == ElementKind.METHOD && e.getSimpleName().equals(fn.getSimpleName())
        ).count();
        if (overloads > 1) {
            var types = new StringJoiner(",", "(", ")");
            for (var arg : fn.getParameters()) types.add(arg.asType().toString());
            key += types.toString();
        }
        return key;
    }

    String value(VariableElement symbol) {
        if (!(symbol.getEnclosingElement() instanceof ExecutableElement owner)) return null;
        String name = method(owner);
        if (name == null) return null;
        return "value:" + name + ":" + symbol.getSimpleName();
    }

    void emit(Tree site, String from, String relation, String to) {
        if (from == null || to == null || from.equals(to)) return;
        CompilationUnitTree source = getCurrentPath().getCompilationUnit();
        long start = trees.getSourcePositions().getStartPosition(source, site);
        if (start < 0) return;
        String path = names.get(source.getSourceFile().toUri());
        long line = source.getLineMap().getLineNumber(start);
        System.out.println(encode(path)+"\t"+encode(from)+"\t"+relation+"\t"+encode(to)+"\t"+line);
    }

    // Only literal concatenation and local, compiler-attributed String constants.
    // The Python reader checks the annotation import before using a hint.
    private String pathValue(TreePath path, int depth) {
        if (depth > 16) return null;
        Tree tree = path.getLeaf();
        if (tree instanceof LiteralTree literal && literal.getValue() instanceof String s) return s;
        if (tree instanceof BinaryTree sum && tree.getKind() == Tree.Kind.PLUS) {
            String left = pathValue(new TreePath(path, sum.getLeftOperand()), depth+1);
            String right = pathValue(new TreePath(path, sum.getRightOperand()), depth+1);
            return left == null || right == null ? null : left + right;
        }
        if ((tree instanceof MemberSelectTree || tree instanceof IdentifierTree)
                && trees.getElement(path) instanceof VariableElement field
                && trees.getPath(field) != null && field.getConstantValue() instanceof String s) return s;
        return null;
    }

    public Void visitAnnotation(AnnotationTree node, Void ignored) {
        String type = node.getAnnotationType().toString();
        if ((type.equals("Path") || type.equals("jakarta.ws.rs.Path") || type.equals("javax.ws.rs.Path"))
                && node.getArguments().size() == 1) {
            TreePath path = new TreePath(getCurrentPath(), node.getArguments().get(0));
            if (path.getLeaf() instanceof AssignmentTree pair)
                path = new TreePath(path, pair.getExpression());
            String value = pathValue(path, 0);
            if (value != null && value.length() <= 512) {
                CompilationUnitTree unit = getCurrentPath().getCompilationUnit();
                long offset = trees.getSourcePositions().getStartPosition(unit, node);
                emit(node, Long.toString(offset), "java_path_hint", "/" + value);
            }
        }
        return super.visitAnnotation(node, ignored);
    }

    void flow(ExpressionTree expression, String target) {
        if (expression == null || target == null) return;
        new TreePathScanner<Void, Void>() {
            public Void visitIdentifier(IdentifierTree node, Void ignored) {
                if (trees.getElement(getCurrentPath()) instanceof VariableElement input)
                    emit(node, value(input), "java_flows", target);
                return null;
            }
            public Void visitMethodInvocation(MethodInvocationTree node, Void ignored) {
                if (trees.getElement(getCurrentPath()) instanceof ExecutableElement fn) {
                    String resolved = method(fn);
                    if (resolved != null) emit(node, "return:" + resolved, "java_returns", target);
                }
                return null;
            }
            public Void visitLambdaExpression(LambdaExpressionTree node, Void ignored) { return null; }
        }.scan(new TreePath(getCurrentPath(), expression), null);
    }

    public Void visitMethod(MethodTree node, Void ignored) {
        ExecutableElement previous = current;
        current = trees.getElement(getCurrentPath()) instanceof ExecutableElement e ? e : null;
        overrides(node);
        super.visitMethod(node, ignored);
        current = previous;
        return null;
    }

    // Link an implementation to the closest declarations it overrides. This is a
    // candidate for dynamic dispatch, not proof of which bean runs.
    void overrides(MethodTree node) {
        if (current == null || method(current) == null
                || current.getModifiers().contains(Modifier.STATIC)
                || !(current.getEnclosingElement() instanceof TypeElement owner)) return;
        ArrayDeque<TypeMirror> pending = new ArrayDeque<>(types.directSupertypes(owner.asType()));
        Set<Element> seen = new HashSet<>();
        while (!pending.isEmpty()) {
            TypeMirror next = pending.poll();
            if (!(types.asElement(next) instanceof TypeElement parent) || !seen.add(parent)) continue;
            boolean found = false;
            for (Element member : parent.getEnclosedElements()) {
                if (member instanceof ExecutableElement base && elements.overrides(current, base, owner)) {
                    emit(node, method(current), "java_overrides", method(base));
                    found = true;
                }
            }
            if (!found) pending.addAll(types.directSupertypes(next));
        }
    }

    void gap(MethodInvocationTree node, Element target) {
        CompilationUnitTree unit = getCurrentPath().getCompilationUnit();
        var positions = trees.getSourcePositions();
        long start = positions.getStartPosition(unit, node);
        // javac inserts implicit super() calls with a start but no source end.
        if (start < 0 || positions.getEndPosition(unit, node) <= start) return;
        var select = node.getMethodSelect();
        String name = select instanceof IdentifierTree id ? id.getName().toString() :
            select instanceof MemberSelectTree member ? member.getIdentifier().toString() : "";
        if (name.equals("super") || name.equals("this")) return;
        gaps++;
        if (gaps > 25) return;
        String reason = target instanceof ExecutableElement fn && trees.getPath(fn) != null
            ? "no_body" : "no_declaration";
        long line = unit.getLineMap().getLineNumber(start);
        long column = start - unit.getLineMap().getStartPosition(line) + 1;
        System.out.println("site\t"+line+"\t"+column+"\t"+reason+"\t"+encode(name.length() <= 80 ? name : ""));
    }

    // Attribute the wrapper and URI getter separately. Neither the wrapper name
    // nor a method named "get...Uri" alone establishes an HTTP call.
    String requestVerb(ExecutableElement fn) {
        MethodTree body = trees.getTree(fn);
        if (fn.getParameters().isEmpty() || body == null || body.getBody() == null) return null;
        String first = fn.getParameters().get(0).getSimpleName().toString();
        String verb = null, request = null;
        for (StatementTree stmt : body.getBody().getStatements()) {
            if (!(stmt instanceof VariableTree local)) continue;
            ExpressionTree value = local.getInitializer();
            while (value instanceof MethodInvocationTree call
                    && call.getMethodSelect() instanceof MemberSelectTree selected) {
                String name = selected.getIdentifier().toString();
                if (selected.getExpression().toString().equals("RequestEntity")
                        && Set.of("post","put","get","patch","delete").contains(name)
                        && call.getArguments().size() == 1 && call.getArguments().get(0).toString().equals(first)) {
                    verb = name.toUpperCase(Locale.ROOT);
                    request = local.getName().toString();
                }
                if (name.equals("exchange") && !call.getArguments().isEmpty()
                        && call.getArguments().get(0).toString().equals(request)) return verb;
                value = selected.getExpression();
            }
        }
        return null;
    }

    void wrappedHttp(MethodInvocationTree node, ExecutableElement target) {
        if (node.getArguments().isEmpty() || !(node.getArguments().get(0) instanceof MethodInvocationTree getter)
                || !getter.getArguments().isEmpty()) return;
        Element symbol = trees.getElement(new TreePath(getCurrentPath(), getter));
        if (!(symbol instanceof ExecutableElement accessor) || method(accessor) == null) return;
        MethodTree decl = trees.getTree(accessor);
        if (decl.getBody() == null) return;
        var statements = decl.getBody().getStatements();
        if (statements.size()!=1 || !(statements.get(0) instanceof ReturnTree result)
                || !(result.getExpression() instanceof MethodInvocationTree uri)
                || !(uri.getMethodSelect() instanceof MemberSelectTree select)
                || !select.getIdentifier().contentEquals("toUri")
                || !(select.getExpression() instanceof NewClassTree service)
                || !service.getIdentifier().toString().equals("ServiceUri")
                || service.getArguments().size()!=3
                || !(service.getArguments().get(0) instanceof NewClassTree host)
                || !host.getIdentifier().toString().equals("Hostname") || host.getArguments().size()!=1
                || !(host.getArguments().get(0) instanceof LiteralTree label)
                || !(label.getValue() instanceof String name) || !name.matches("[a-z][a-z0-9-]*")
                || !(service.getArguments().get(2) instanceof LiteralTree endpoint)
                || !(endpoint.getValue() instanceof String path) || !path.matches("/[a-zA-Z0-9_./-]*")) return;
        String verb = requestVerb(target);
        if (verb != null) emit(node, method(current), "java_http", "service-http:"+verb+" "+name+path);
    }

    public Void visitMethodInvocation(MethodInvocationTree node, Void ignored) {
        Element symbol = trees.getElement(getCurrentPath());
        if (symbol instanceof ExecutableElement target && method(target) != null) {
            emit(node, method(current), "java_calls", method(target));
            wrappedHttp(node, target);
            int count = Math.min(node.getArguments().size(), target.getParameters().size());
            for (int i=0; i<count; i++)
                flow(node.getArguments().get(i), value(target.getParameters().get(i)));
        } else {
            gap(node, symbol);
        }
        return super.visitMethodInvocation(node, ignored);
    }

    public Void visitVariable(VariableTree node, Void ignored) {
        if (trees.getElement(getCurrentPath()) instanceof VariableElement local)
            flow(node.getInitializer(), value(local));
        return super.visitVariable(node, ignored);
    }

    public Void visitReturn(ReturnTree node, Void ignored) {
        String caller = method(current);
        if (caller != null) flow(node.getExpression(), "return:" + caller);
        return super.visitReturn(node, ignored);
    }

    public static void main(String[] args) throws Exception {
        var input = new BufferedReader(new InputStreamReader(System.in, StandardCharsets.UTF_8));
        List<Source> files = new ArrayList<>();
        Map<URI,String> names = new HashMap<>();
        for (String row; (row = input.readLine()) != null;) {
            String[] fields = row.split("\t", -1);
            String name = decode(fields[0]);
            Source src = new Source(name, decode(fields[1]));
            names.put(src.toUri(), name);
            files.add(src);
        }
        JavaCompiler compiler = ToolProvider.getSystemJavaCompiler();
        try (var manager = compiler.getStandardFileManager(null, Locale.ROOT, StandardCharsets.UTF_8)) {
            manager.setLocation(StandardLocation.CLASS_PATH, List.of());
            manager.setLocation(StandardLocation.SOURCE_PATH, List.of());
            var task = (JavacTask) compiler.getTask(null, manager, diagnostic -> {},
                List.of("-proc:none", "-implicit:none"), null, files);
            var units = task.parse();
            task.analyze();
            var scanner = new AnalyzeJava(task, names);
            for (var unit : units) {
                scanner.gaps = 0;
                scanner.scan(unit, null);
                if (scanner.gaps > 0)
                    System.out.println("gaps\t"+encode(names.get(unit.getSourceFile().toUri()))+"\t"+scanner.gaps);
            }
        }
    }
}
