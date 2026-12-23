// Feed a committed or working snapshot to TypeScript. Do not load project plugins,
// tsconfig, declarations from node_modules, or any files outside the input.
const ts = require("typescript");
const fs = require("node:fs");
const input = JSON.parse(fs.readFileSync(0, "utf8"));
const files = new Map(Object.entries(input).map(([name, body]) => ["/" + name, body]));
const options = {
  target: ts.ScriptTarget.ESNext, module: ts.ModuleKind.ESNext,
  noEmit: true, noLib: true, types: [], strict: true,
  moduleResolution: ts.ModuleResolutionKind.Bundler
};
const host = {
  fileExists: name => files.has(name),
  readFile: name => files.get(name),
  getSourceFile: (name, version) => files.has(name)
    ? ts.createSourceFile(name, files.get(name), version, true) : undefined,
  getDefaultLibFileName: () => "",
  getCurrentDirectory: () => "/",
  getCanonicalFileName: name => name,
  getNewLine: () => "\n",
  useCaseSensitiveFileNames: () => true,
  writeFile: () => { throw new Error("Unexpected compiler output"); }
};
const program = ts.createProgram([...files.keys()], options, host);
const checker = program.getTypeChecker();
const output = new Map();
const unresolved = new Map();

function recordGap(call) {
  const source = call.getSourceFile();
  const path = id(source);
  if (!unresolved.has(path)) unresolved.set(path, {count: 0, samples: []});
  const gaps = unresolved.get(path);
  gaps.count++;
  if (gaps.samples.length >= 25) return;
  const decl = checker.getResolvedSignature(call)?.declaration;
  const reason = !decl ? "no_declaration" : !decl.body ? "no_body" : "unsupported_declaration";
  const start = call.getStart();
  let pos = source.getLineAndCharacterOfPosition(start);
  // Match LF-delimited excerpts even for raw input with lone CR or Unicode separators.
  if (/\r(?!\n)|[\u2028\u2029]/.test(source.text)) {
    const prefix = source.text.slice(0, start);
    pos = {line: prefix.split("\n").length - 1, character: start - prefix.lastIndexOf("\n") - 1};
  }
  const expr = call.expression;
  const name = ts.isIdentifier(expr) ? expr :
    ts.isPropertyAccessExpression(expr) && ts.isIdentifier(expr.name) ? expr.name : undefined;
  gaps.samples.push({
    line: pos.line + 1, column: pos.character + 1, reason,
    name: name && name.text.length <= 80 ? name.text : null
  });
}

const id = source => source.fileName.slice(1);
const line = node => node.getSourceFile().getLineAndCharacterOfPosition(node.getStart()).line + 1;

// Identify factories by the imported SDK symbol, including renamed imports.
// Do not treat an arbitrary function returning a callable as a workflow.
function workflowFactory(decl) {
  if (!decl || !ts.isVariableDeclaration(decl) || !ts.isIdentifier(decl.name) ||
      !(decl.parent.flags & ts.NodeFlags.Const) || !decl.initializer ||
      !ts.isCallExpression(decl.initializer)) return;
  const expr = decl.initializer.expression;
  if (!ts.isIdentifier(expr)) return;
  const imports = checker.getSymbolAtLocation(expr)?.declarations;
  if (imports?.length !== 1 || !ts.isImportSpecifier(imports[0])) return;
  const spec = imports[0];
  const source = spec.parent.parent.parent.moduleSpecifier;
  if (spec.isTypeOnly || spec.parent.parent.isTypeOnly || !ts.isStringLiteral(source) ||
      !["@medusajs/framework/workflows-sdk", "@medusajs/workflows-sdk"].includes(source.text)) return;
  const name = (spec.propertyName || spec.name).text;
  if (name === "createStep" || name === "createWorkflow") return name;
}

function workflowTarget(call) {
  let expr = call.expression;
  const nested = ts.isPropertyAccessExpression(expr) && expr.name.text === "runAsStep";
  if (nested) expr = expr.expression;
  if (!ts.isIdentifier(expr)) return;
  let symbol = checker.getSymbolAtLocation(expr);
  if (symbol && symbol.flags & ts.SymbolFlags.Alias) symbol = checker.getAliasedSymbol(symbol);
  const decl = symbol?.valueDeclaration;
  if (workflowFactory(decl) === (nested ? "createWorkflow" : "createStep")) return decl;
}

function scope(node) {
  const names = [];
  for (let cur = node; cur && !ts.isSourceFile(cur); cur = cur.parent) {
    if (ts.isClassDeclaration(cur) || ts.isFunctionDeclaration(cur) ||
        ts.isMethodDeclaration(cur) || (ts.isVariableDeclaration(cur) && cur.initializer &&
        (ts.isArrowFunction(cur.initializer) || ts.isFunctionExpression(cur.initializer) || workflowFactory(cur)))) {
      if (cur.name) names.unshift(cur.name.getText());
    }
  }
  return ["typescript:" + id(node.getSourceFile()), ...names].join(".");
}

function emit(node, from, relation, to) {
  if (!from || !to || from === to) return;
  const record = [id(node.getSourceFile()), from, relation, to, line(node)];
  output.set(JSON.stringify(record), record);
}

function callee(call) {
  const decl = checker.getResolvedSignature(call)?.declaration;
  if (!decl || !decl.body || !files.has(decl.getSourceFile().fileName)) return;
  if (ts.isFunctionDeclaration(decl) || ts.isMethodDeclaration(decl) ||
      ((ts.isFunctionExpression(decl) || ts.isArrowFunction(decl)) && ts.isVariableDeclaration(decl.parent))) {
    return decl;
  }
}

function value(node) {
  if (!node || !ts.isIdentifier(node)) return;
  const decl = checker.getSymbolAtLocation(node)?.valueDeclaration;
  if (decl && (ts.isParameter(decl) || ts.isVariableDeclaration(decl))) {
    return "value:" + scope(decl) + ":" + node.text + "@" + line(decl);
  }
}

function dependencies(expr, dest, site) {
  if (!expr || !dest) return;
  if (ts.isCallExpression(expr)) {
    const fn = callee(expr);
    if (fn) emit(site, "return:" + scope(fn), "ts_returns", dest);
    return;
  }
  if (ts.isFunctionLike(expr)) return;
  if (ts.isIdentifier(expr)) emit(site, value(expr), "ts_flows", dest);
  ts.forEachChild(expr, child => dependencies(child, dest, site));
}

// Evaluate a narrow expression subset. Unknown parameters can stand for a
// single path segment, never an unknown host. Cap expansion on cyclic aliases.
function urlPattern(expr, remaining = {steps: 48}) {
  if (!expr || --remaining.steps < 0) return;
  if (ts.isStringLiteralLike(expr)) return expr.text;
  if (ts.isParenthesizedExpression(expr)) return urlPattern(expr.expression, remaining);
  if (ts.isBinaryExpression(expr) && expr.operatorToken.kind === ts.SyntaxKind.PlusToken) {
    const left = urlPattern(expr.left, remaining);
    const right = urlPattern(expr.right, remaining);
    if (left !== undefined && right !== undefined) return left + right;
  }
  if (ts.isTemplateExpression(expr)) {
    let result = expr.head.text;
    for (const span of expr.templateSpans) {
      const value = urlPattern(span.expression, remaining) ??
        (ts.isIdentifier(span.expression) ? "{}" : undefined);
      if (value === undefined) return;
      result += value + span.literal.text;
    }
    return result;
  }
  if (ts.isIdentifier(expr) || ts.isPropertyAccessExpression(expr)) {
    const symbol = checker.getSymbolAtLocation(ts.isIdentifier(expr) ? expr : expr.name);
    const decl = symbol?.valueDeclaration;
    if (decl && ts.isParameter(decl)) return "{}";
    if (decl?.initializer) return urlPattern(decl.initializer, remaining);
  }
}

function httpCall(node) {
  if (!ts.isPropertyAccessExpression(node.expression)) return;
  const client = node.expression.expression.getText();
  const method = node.expression.name.text.toUpperCase();
  if (!["this.http", "http", "axios"].includes(client) ||
      !["GET", "PUT", "PATCH", "POST", "DELETE"].includes(method)) return;
  const pattern = urlPattern(node.arguments[0]);
  if (!pattern || !/^https?:\/\/[^\s@{}?#/]+(?:\/|$)/.test(pattern)) return;
  const url = pattern.split(/[?#]/, 1)[0];
  if (url.length > 460 || url.split("/").some(s => /[{}]/.test(s) && s !== "{}")) return;
  emit(node, scope(node), "ts_http", "http:" + method + " " + url);
}

function visit(node, guards = []) {
  if (ts.isFunctionLike(node)) guards = [];
  if (ts.isIfStatement(node)) {
    const guard = "condition:" + scope(node) + ":" + line(node);
    dependencies(node.expression, guard, node);
    visit(node.expression, guards);
    for (const outer of guards) emit(node, outer, "ts_controls", guard);
    visit(node.thenStatement, [...guards, guard]);
    if (node.elseStatement) visit(node.elseStatement, [...guards, guard]);
    return;
  }
  if (ts.isVariableDeclaration(node) && node.initializer) {
    dependencies(node.initializer, value(node.name), node);
  }
  if (ts.isReturnStatement(node) || (ts.isArrowFunction(node) && !ts.isBlock(node.body))) {
    const dest = "return:" + scope(node);
    dependencies(ts.isArrowFunction(node) ? node.body : node.expression, dest, node);
    for (const guard of guards) emit(node, guard, "ts_controls", dest);
  }
  if (ts.isCallExpression(node)) {
    httpCall(node);
    const fn = callee(node);
    if (fn) {
      emit(node, scope(node), "ts_calls", scope(fn));
      for (const guard of guards) emit(node, guard, "ts_controls", scope(fn));
      node.arguments.forEach((arg, i) => {
        const formal = fn.parameters[i];
        if (formal && !formal.dotDotDotToken) dependencies(arg, value(formal.name), node);
      });
    } else {
      const target = workflowTarget(node);
      if (target) emit(node, scope(node), "ts_workflow", scope(target));
      else recordGap(node);
    }
    if (node.expression.getText() === "fetch" && node.arguments.length &&
        ts.isStringLiteral(node.arguments[0])) {
      const target = node.arguments[0].text;
      if (/^https?:\/\/[^@?#\s]+$/.test(target)) {
        for (const guard of guards) emit(node, guard, "ts_controls", "url:" + target);
        dependencies(node.arguments[1], "url:" + target, node);
      }
    }
  }
  ts.forEachChild(node, child => visit(child, guards));
}

for (const source of program.getSourceFiles()) {
  if (!source.isDeclarationFile) visit(source);
}
process.stdout.write(JSON.stringify({edges: [...output.values()], unresolved: [...unresolved]}));
