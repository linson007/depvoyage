"""Offline gRPC candidates from generated names, Go calls and explicit registrations."""

import json
import re
from collections import defaultdict
from pathlib import PurePosixPath

from depvoyage.languages import field, parser, string, text

IDENT = r"[A-Za-z_]\w*"
RPC = re.compile(rf"/({IDENT}(?:\.{IDENT})*)\.({IDENT})/({IDENT})")


def nodes(root, *types, skip=()):
    pending = [root]
    while pending:
        node = pending.pop()
        if node.type in types:
            yield node
        if node.type not in skip:
            pending.extend(reversed(node.named_children))


def proto(path, source):
    """Read package and top-level service declarations without opening imports."""
    tokens = re.compile(r"""//[^\n]*|/\*.*?\*/|"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[\w.]+|[{}();]""", re.S)
    package = service = ""
    depth = 0
    previous = ""
    messages = {}
    number = re.compile(r"\s*=\s*\d+")
    for token in tokens.finditer(source):
        word = token.group()
        if word.startswith(("/", '"', "'")):
            continue
        if word == "{":
            depth += 1
        elif word == "}":
            messages.pop(depth, None)
            depth -= 1
            if depth == 0:
                service = ""
        elif previous == "message":
            messages[depth + 1] = word
        elif (
            depth in messages
            and re.fullmatch(IDENT, word)
            and number.match(source, token.end())
            and re.fullmatch(r"[.\w]+", previous)
        ):
            name = ".".join(messages.values())
            field_id = f"field:{path}#{name}.{word}"
            line = source.count("\n", 0, token.start()) + 1
            yield f"proto:{path}.{name}", "declares_field", field_id, line
            yield field_id, "declares_type", "type:" + previous, line
        elif previous == "package" and depth == 0:
            package = word
        elif previous == "service" and depth == 0:
            service = word
        elif (
            previous == "rpc"
            and service
            and depth == 1
            and re.fullmatch(IDENT, word)
            and re.fullmatch(IDENT, service)
        ):
            yield (
                f"proto:{path}.{service}",
                "declares_rpc",
                "grpc:" + (package + "." if package else "") + f"{service}/{word}",
                source.count("\n", 0, token.start()) + 1,
            )
        previous = word


def javascript(path, source):
    if "addService" not in source or "grpc" not in source:
        return
    tree = parser("typescript").parse(source.encode()).root_node
    if tree.has_error:
        raise SyntaxError(path)
    calls = list(nodes(tree, "call_expression"))
    if not any(re.fullmatch(r"""require\(['"](?:@grpc/grpc-js|grpc)['"]\)""", text(c)) for c in calls):
        return
    definitions = defaultdict(list)
    for fn in nodes(tree, "function_declaration", "method_definition"):
        name = text(field(fn, "name"))
        if fn.type == "method_definition":
            owner = fn.parent.parent
            if owner.type != "class_declaration":
                continue
            name = text(field(owner, "name")) + "." + name
        definitions[name].append(fn)
    aliases = defaultdict(list)
    for decl in nodes(tree, "variable_declarator"):
        if not text(decl.parent).startswith("const "):
            continue
        value = text(field(decl, "value"))
        if value.startswith("this.packages.") and len(value.split(".")) >= 4:
            aliases[text(field(decl, "name"))].append(".".join(value.split(".")[3:]))
        elif value.startswith("grpc.loadPackageDefinition("):
            aliases[text(field(decl, "name"))].append("")
    for call in calls:
        if not text(field(call, "function")).endswith(".addService"):
            continue
        arguments = field(call, "arguments")
        if not arguments:
            continue
        args = arguments.named_children
        if len(args) != 2 or args[1].type != "object":
            continue
        parts = text(args[0]).split(".")
        if len(parts) < 3 or parts[-1] != "service" or len(aliases[parts[0]]) != 1:
            continue
        package = ".".join(filter(None, [aliases[parts[0]][0], *parts[1:-2]]))
        for pair in args[1].named_children:
            if pair.type != "pair":
                continue
            key = text(field(pair, "key"))
            name = text(field(pair, "value")).removesuffix(".bind(this)")
            wire = f"/{package}.{parts[-2]}/{key[:1].upper() + key[1:]}"
            if RPC.fullmatch(wire) and len(definitions[name]) == 1:
                yield (
                    "grpc:" + wire[1:],
                    "grpc_handler",
                    "javascript:" + path + "." + name,
                    pair.start_point.row + 1,
                )


def module(path, source, ports):
    for line, body in enumerate(source.splitlines(), 1):
        match = re.fullmatch(r'\s*module\s+([^\s"]+)\s*(?://.*)?', body)
        if match:
            ports.append((match[1], "rpc_module", "", line))
            break


def receiver(fn):
    params = field(fn, "receiver")
    if params and params.named_children:
        arg = params.named_children[0]
        return text(field(arg, "name")), text(field(arg, "type")).lstrip("*")
    return "", ""


def go(path, tree, ports):
    """Store only file-local facts. Link against other files after a successful refresh."""
    if path.endswith("_grpc.pb.go"):
        for const in nodes(tree, "const_spec"):
            value = field(const, "value")
            if not value or len(value.named_children) != 1:
                continue
            wire = string(value.named_children[0])
            match = RPC.fullmatch(wire or "")
            if match and text(field(const, "name")) == f"{match[2]}_{match[3]}_FullMethodName":
                ports.append((wire[1:], "rpc_wire", "", const.start_point.row + 1))
        return
    imports = {}
    for spec in nodes(tree, "import_spec"):
        package = string(field(spec, "path"))
        if package:
            alias = text(field(spec, "name")) or package.split("/")[-1]
            imports[alias] = package
    fields = {}
    for spec in nodes(tree, "type_spec"):
        name = text(field(spec, "name"))
        for decl in nodes(spec, "field_declaration"):
            typ = text(field(decl, "type"))
            if typ.endswith("Client"):
                fields[name, text(field(decl, "name"))] = typ[:-6]
    for fn in tree.named_children:
        if fn.type not in ("method_declaration", "function_declaration"):
            continue
        var, owner = receiver(fn)
        name = text(field(fn, "name"))
        caller = f"go:{path}." + (owner + "." if owner else "") + name
        if owner and name[:1].isupper() and "context.Context" in text(field(fn, "parameters")):
            ports.append((owner + "." + name, "rpc_method", caller, fn.start_point.row + 1))
        body = field(fn, "body")
        if not body:
            continue

        def client(expr):
            if expr.type == "call_expression":
                ctor = text(field(expr, "function"))
                match = re.fullmatch(rf"({IDENT})\.New({IDENT})Client", ctor)
                if match:
                    return match[1] + "." + match[2]
            if expr.type == "selector_expression" and var and text(field(expr, "operand")) == var:
                return fields.get((owner, text(field(expr, "field"))))

        def local_server(expr):
            if (
                expr.type == "unary_expression"
                and text(expr).startswith("&")
                and expr.named_children[0].type == "composite_literal"
            ):
                typ = text(field(expr.named_children[0], "type"))
                if re.fullmatch(IDENT, typ):
                    return typ

        assigned = defaultdict(set)
        for stmt in nodes(body, "short_var_declaration", "assignment_statement", skip=("func_literal",)):
            lhs = field(stmt, "left").named_children
            rhs = field(stmt, "right").named_children
            for i, target in enumerate(lhs):
                if target.type != "identifier":
                    continue
                r = rhs[i] if len(lhs) == len(rhs) else None
                typ = (client(r) or local_server(r)) if r else None
                assigned[text(target)].add(typ)
        unique = {k: next(iter(v)) for k, v in assigned.items() if len(v) == 1}
        for call in nodes(body, "call_expression", skip=("func_literal",)):
            selector = field(call, "function")
            if selector.type != "selector_expression":
                continue
            operand = field(selector, "operand")
            method = text(field(selector, "field"))
            line = selector.start_point.row + 1
            register = re.fullmatch(rf"Register({IDENT})Server", method)
            if register and text(operand) in imports:
                args = field(call, "arguments").named_children
                if len(args) == 2:
                    handler = local_server(args[1]) or unique.get(text(args[1]))
                    if handler and re.fullmatch(IDENT, handler):
                        ports.append(
                            (json.dumps([imports[text(operand)], register[1]]), "rpc_register", handler, line)
                        )
                continue
            typ = client(operand) or unique.get(text(operand))
            if typ and "." in typ:
                alias, service = typ.split(".", 1)
                if alias in imports:
                    ports.append((json.dumps([imports[alias], service, method]), "rpc_client", caller, line))


def resolve(db):
    """Refresh inferred edges from compact bindings, without reopening source files."""
    db.execute("DELETE FROM edges WHERE rel IN ('grpc_calls','grpc_go_handler')")
    rows = db.execute(
        "SELECT path,symbol,role,node,line FROM bindings WHERE role GLOB 'rpc_*' ORDER BY path,line"
    ).fetchall()
    modules = {
        PurePosixPath(path).parent: symbol for path, symbol, role, _, _ in rows if role == "rpc_module"
    }

    def scope(file):
        base = next((p for p in file.parents if p in modules), None)
        return "" if base == PurePosixPath(".") else file.parts[0]

    methods = defaultdict(list)
    wires = defaultdict(lambda: defaultdict(set))
    for path, symbol, role, node, line in rows:
        file = PurePosixPath(path)
        if role == "rpc_method":
            methods[file.parent, symbol].append((path, node, line))
        elif role == "rpc_wire":
            base = next((p for p in file.parents if p in modules), None)
            if base is None:
                continue
            package = str(PurePosixPath(modules[base]) / file.parent.relative_to(base))
            service, method = symbol.split("/")
            wires[scope(file), package, service.split(".")[-1]][method].add("grpc:" + symbol)
    # Teams often publish generated stubs from a separate checkout. Its full Go
    # package path identifies the contract when only one checkout declares it.
    shared = defaultdict(list)
    for (owner, package, service), found in wires.items():
        shared[package, service].append(found)
    edges = set()
    for path, symbol, role, node, line in rows:
        if role not in ("rpc_client", "rpc_register"):
            continue
        file = PurePosixPath(path)
        package, service, *requested = json.loads(symbol)
        found = wires.get((scope(file), package, service))
        if found is None:
            published = shared.get((package, service), ())
            found = published[0] if len(published) == 1 else {}
        for method, targets in found.items():
            if len(targets) != 1:
                continue
            rpc = next(iter(targets))
            if role == "rpc_client":
                if requested == [method]:
                    edges.add((path, node, "grpc_calls", rpc, line))
            else:
                matches = methods[file.parent, node + "." + method]
                if len(matches) == 1:
                    target_path, handler, n = matches[0]
                    edges.add((target_path, rpc, "grpc_go_handler", handler, n))
    db.executemany("INSERT INTO edges VALUES(?,?,?,?,?)", sorted(edges))
