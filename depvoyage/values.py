"""Evaluate visible string expressions without executing code.

Unknown fragments become ``{}``. A leading ``${key}`` refers to configuration and
``${@Name.CONST}`` to a constant declared in another file. Both resolve after indexing.
"""

import re
from collections import defaultdict
from urllib.parse import urlsplit

UNKNOWN = "{}"
LOOPBACK = {"localhost", "127.0.0.1", "0.0.0.0", "::1"}
KEY = r"@?[\w.-]+"
REFERENCE = re.compile(r"\$\{(" + KEY + r")\}")
CONSTANT = re.compile(r"(?:\w+\.)*(?:[A-Z][A-Z0-9_]{2,}|[A-Z]\w*)")
NAMED = re.compile(r"topic|queue|url|uri|host|endpoint|channel|event", re.I)
FUNCTIONS = {
    "method_declaration",
    "constructor_declaration",
    "function_declaration",
    "method_definition",
    "arrow_function",
    "function_expression",
    "lambda_expression",
    "func_literal",
}


def settle(value):
    """Choose a non-local default and keep only a leading configuration reference."""
    if value is None:
        return None
    match = re.match(r"\$\{([\w.-]+):([^{}]*)\}", value)
    default = None
    if match:
        default = match[2]
        value = "${" + match[1] + "}" + value[match.end() :]
    head = REFERENCE.match(value)
    start = head.end() if head else 0
    return value[:start] + re.sub(r"\$\{[^{}]*\}", UNKNOWN, value[start:]), default


def remote(value):
    """A development default such as localhost says nothing about a deployed peer."""
    try:
        return bool(value) and urlsplit(value).hostname not in LOOPBACK
    except ValueError:
        return False


class Values:
    """Resolve names with exactly one visible write in the nearest declaring scope."""

    def __init__(self, language, root):
        from depvoyage.languages import field, string, text

        self.field, self.string, self.text = field, string, text
        self.language = language
        self.writes = defaultdict(list)
        self.constants = []
        self.helpers = defaultdict(list)
        self.invocations = defaultdict(list)
        self.bound = {}
        pending = [root]
        while pending:
            node = pending.pop()
            self.collect(node)
            pending.extend(reversed(node.named_children))

    def scope(self, node):
        node = node.parent
        while node:
            if node.type in FUNCTIONS:
                return node.id
            node = node.parent
        return None

    def annotated(self, node):
        for child in node.named_children:
            if child.type == "modifiers":
                for item in child.named_children:
                    if item.type == "annotation" and self.text(self.field(item, "name")) == "Value":
                        args = self.field(item, "arguments").named_children
                        if args:
                            return args[0]

    def collect(self, node):
        text, field = self.text, self.field
        kind = node.type
        if kind in ("method_declaration", "function_declaration"):
            self.helpers[text(field(node, "name"))].append(node)
        elif kind == "method_invocation" and self.language == "java":
            self.invocations[text(field(node, "name"))].append(node)
        elif kind == "method_reference" and self.language == "java" and node.named_children:
            self.invocations[text(node.named_children[-1])].append(node)
        elif kind == "variable_declarator" and (value := field(node, "value")):
            if value.type in ("arrow_function", "function_expression"):
                self.helpers[text(field(node, "name"))].append(value)
        if kind == "field_declaration" and self.language == "java":
            injected = self.annotated(node)
            for var in node.named_children:
                if var.type == "variable_declarator":
                    value = injected or field(var, "value")
                    if value:
                        self.writes[None, text(field(var, "name"))].append(value)
                        self.constant(node, var, value)
        elif kind in (
            "formal_parameter",
            "required_parameter",
            "optional_parameter",
            "parameter_declaration",
        ):
            injected = self.annotated(node) if kind == "formal_parameter" else None
            names = [c for c in node.named_children if c.type == "identifier"]
            for name in names:
                self.writes[self.scope(node), text(name)].append(injected)
        elif kind == "variable_declarator" and node.parent.type != "field_declaration":
            name = field(node, "name")
            value = field(node, "value")
            if name and name.type == "identifier":
                self.writes[self.scope(node), text(name)].append(value)
                if self.scope(node) is None and value:
                    self.constant(node, node, value)
            elif name:
                for child in name.named_children:
                    self.writes[self.scope(node), text(child)].append(None)
        elif kind == "public_field_definition":
            if value := field(node, "value"):
                self.writes[None, text(field(node, "name"))].append(value)
        elif kind in ("const_spec", "var_spec"):
            names = [c for c in node.named_children if c.type == "identifier"]
            value = field(node, "value")
            values = value.named_children if value else []
            for i, name in enumerate(names):
                item = values[i] if len(values) == len(names) else None
                self.writes[self.scope(node), text(name)].append(item)
                if kind == "const_spec" and item and self.scope(node) is None:
                    self.constant(node, name, item)
        elif kind in ("short_var_declaration", "assignment_statement"):
            left, right = field(node, "left").named_children, field(node, "right").named_children
            for i, name in enumerate(left):
                if name.type == "identifier":
                    self.write(node, text(name), right[i] if len(left) == len(right) else None)
        elif kind in ("assignment_expression", "augmented_assignment_expression"):
            left = field(node, "left")
            name = text(left)
            value = field(node, "right")
            if kind != "assignment_expression" or text(field(node, "operator")) not in ("", "="):
                value = None
            if name.startswith("this."):
                self.writes[None, name[5:]].append(value)
            elif left.type == "identifier":
                self.write(node, name, value)

    def write(self, node, name, value):
        """Assignments update the closest existing binding, or declare one."""
        scope = node.parent
        while scope:
            if scope.type in FUNCTIONS and (scope.id, name) in self.writes:
                self.writes[scope.id, name].append(value)
                return
            scope = scope.parent
        key = (None, name) if (None, name) in self.writes else (self.scope(node), name)
        self.writes[key].append(value)

    def constant(self, owner, name, value):
        self.constants.append((owner, name, value))

    def exported(self, path):
        """Yield only named topic or URL constants. Other string values can be secrets."""
        stem = path.rsplit("/", 1)[-1].partition(".")[0]
        for owner, name, value in self.constants:
            label = self.text(self.field(name, "name") or name)
            holder = stem
            if self.language == "java":
                parent = owner.parent.parent
                holder = self.text(self.field(parent, "name")) if parent else stem
                if "final" not in self.text(owner).split("=")[0].split():
                    # Interface fields are implicitly final.
                    if not parent or parent.type != "interface_declaration":
                        continue
            elif self.language == "go":
                root = owner
                while root.parent:
                    root = root.parent
                holder = next(
                    (
                        self.text(c.named_children[0])
                        for c in root.named_children
                        if c.type == "package_clause"
                    ),
                    stem,
                )
            elif not self.text(owner.parent).startswith("const "):
                continue
            if self.language not in ("java", "go"):
                while value.type in ("as_expression", "satisfies_expression", "parenthesized_expression"):
                    value = value.named_children[0]
                if value.type == "object":
                    for pair in value.named_children:
                        if pair.type == "pair" and NAMED.search(label):
                            item = self.evaluate(self.field(pair, "value"))
                            if item and UNKNOWN not in item:
                                key = self.text(self.field(pair, "key")).strip("'\"")
                                yield label + "." + key, item, pair.start_point.row + 1
                    continue
            if NAMED.search(holder + " " + label):
                item = self.evaluate(value)
                if item and UNKNOWN not in item:
                    yield holder + "." + label, item, name.start_point.row + 1

    def lookup(self, node, name, depth):
        scope = node.parent
        keys = []
        while scope:
            if scope.type in FUNCTIONS:
                keys.append((scope.id, name))
            scope = scope.parent
        for key in [*keys, (None, name)]:
            if key in self.writes:
                values = self.writes[key]
                if key in self.bound and len(values) == 1:
                    return self.bound[key]
                if len(values) == 1 and values[0] is not None:
                    return self.evaluate(values[0], depth + 1)
                return None
        return self.external(name)

    def java_branch(self, node, name, writes):
        """Recognize two direct assignments in one exhaustive if/else immediately dominating a use."""
        field, text = self.field, self.text
        # No alias propagation, loop-carried writes, shadowing or partial branches.
        statement = node
        while statement.parent and statement.parent.type != "block":
            statement = statement.parent
        block = statement.parent
        if not block:
            return None
        assignment = writes[1].parent
        branch = assignment.parent.parent
        if branch.type == "block":
            branch = branch.parent
        if (
            not branch
            or branch.type != "if_statement"
            or branch.parent != block
            or branch.end_byte > statement.start_byte
        ):
            return None
        if not any(
            decl.type == "local_variable_declaration"
            and decl.end_byte < branch.start_byte
            and any(
                v.type == "variable_declarator" and text(field(v, "name")) == name
                for v in decl.named_children
            )
            for decl in block.named_children
        ):
            return None
        for side, expr in zip(("consequence", "alternative"), writes[1:]):
            arm = field(branch, side)
            if arm and arm.type == "block":
                body = [s for s in arm.named_children if "comment" not in s.type]
                arm = body[0] if len(body) == 1 else None
            if (
                not arm
                or arm.type != "expression_statement"
                or expr.parent.parent != arm
                or expr.parent.type != "assignment_expression"
                or text(field(expr.parent, "left")) != name
            ):
                return None
        return branch

    def java_choices(self, node):
        """Surface alternatives only when both arms resolve to complete values."""
        if not node:
            return ()
        field, text = self.field, self.text
        if node.type == "identifier":
            name = text(node)
            writes = self.writes.get((self.scope(node), name), ())
            if len(writes) == 1 and writes[0] and writes[0].type == "ternary_expression":
                node = writes[0]
            elif len(writes) == 3 and writes[1] and writes[2]:
                node = self.java_branch(node, name, writes)
                if not node:
                    return ()
                choices = writes[1:]
            else:
                return ()
        elif node.type != "ternary_expression":
            return ()
        if node.type == "ternary_expression":
            choices = (field(node, "consequence"), field(node, "alternative"))
        if text(field(node, "condition")).strip("() ") in ("true", "false"):
            return ()
        values = [self.evaluate(expr) for expr in choices]
        if not all(value and UNKNOWN not in value for value in values):
            return ()
        return tuple(dict.fromkeys(values))

    def forwarded_url(self, expr):
        """Follow one String parameter from a single direct call in the same class."""
        field, text = self.field, self.text
        first = expr
        while first and first.type == "binary_expression" and text(field(first, "operator")) == "+":
            first = field(first, "left")
        if not first or first.type != "identifier":
            return None
        method = expr.parent
        while method and method.type not in FUNCTIONS:
            method = method.parent
        if not method or method.type != "method_declaration":
            return None
        modifiers = next((text(c) for c in method.named_children if c.type == "modifiers"), "")
        name = text(field(method, "name"))
        sites = self.invocations.get(name, ())
        if "private" not in modifiers.split() or len(self.helpers[name]) != 1 or len(sites) != 1:
            return None
        site = sites[0]
        if site.type != "method_invocation" or text(field(site, "object")) not in ("", "this"):
            return None
        owner = site.parent
        while owner and owner.type != "class_body":
            owner = owner.parent
        if owner != method.parent or self.scope(site) == method.id:
            return None
        params = [p for p in field(method, "parameters").named_children if "comment" not in p.type]
        args = [p for p in field(site, "arguments").named_children if "comment" not in p.type]
        key = method.id, text(first)
        if len(params) != len(args) or self.writes.get(key) != [None]:
            return None
        for param, arg in zip(params, args):
            if text(field(param, "name")) == key[1] and text(field(param, "type")) == "String":
                base = self.evaluate(arg)
                if not base or not base.startswith(("https://", "http://")) or UNKNOWN in base:
                    return None
                previous, self.bound = self.bound, {key: base}
                try:
                    return self.evaluate(expr), site.start_point.row + 1
                finally:
                    self.bound = previous
        return None

    def helper(self, name, args, depth):
        """Follow a local function whose whole body returns one expression.

        Overloads, shadowed names and methods a subclass could replace stay unknown.
        """
        found = self.helpers.get(name, ())
        if len(found) != 1:
            return None
        text, field = self.text, self.field
        node = found[0]
        if self.language == "java":
            modifiers = next((text(c) for c in node.named_children if c.type == "modifiers"), "")
            if not {"private", "static", "final"} & set(modifiers.split()):
                return None
        else:
            outer = node.parent
            while outer:
                if outer.type in FUNCTIONS or outer.type in ("class_body", "statement_block", "block"):
                    return None
                outer = outer.parent
            if node.type == "method_declaration" or any(
                key[1] == name and key[0] is not None for key in list(self.writes)
            ):
                return None
            if len(self.writes.get((None, name), ())) > 1 or text(node).startswith("async"):
                return None
        body = field(node, "body")
        if body is None:
            return None
        if body.type in ("block", "statement_block"):
            inner = [c for c in body.named_children if "comment" not in c.type]
            if len(inner) == 1 and inner[0].type == "statement_list":
                inner = inner[0].named_children
            if len(inner) != 1 or inner[0].type != "return_statement":
                return None
            returned = [c for c in inner[0].named_children if "comment" not in c.type]
            if len(returned) == 1 and returned[0].type == "expression_list":
                returned = returned[0].named_children
            if len(returned) != 1:
                return None
            body = returned[0]
        names = []
        single = field(node, "parameter")
        listed = field(node, "parameters")
        for item in [single] if single else listed.named_children if listed else []:
            if "comment" in item.type:
                continue
            if item.type == "identifier":
                names.append(text(item))
                continue
            if item.type not in ("formal_parameter", "required_parameter", "parameter_declaration"):
                return None
            if field(item, "value"):
                return None
            found = [text(c) for c in item.named_children if c.type == "identifier"]
            if not found:
                return None
            names += found
        if len(names) != len(args):
            return None
        values = {(node.id, key): self.evaluate(arg, depth + 1) for key, arg in zip(names, args)}
        previous, self.bound = self.bound, values
        try:
            return self.evaluate(body, depth + 1)
        finally:
            self.bound = previous

    @staticmethod
    def external(name):
        return "${@" + name + "}" if CONSTANT.fullmatch(name) else None

    def evaluate(self, node, depth=0):
        """Return text with placeholders, or None when nothing is known."""
        if node is None or depth > 8:
            return None
        text, field = self.text, self.field
        kind = node.type
        if (value := self.string(node)) is not None:
            return value
        if kind == "template_string":
            parts = []
            for child in node.children:
                if child.type == "string_fragment":
                    parts.append(text(child))
                elif child.type == "template_substitution":
                    parts.append(self.evaluate(child.named_children[0], depth + 1) or UNKNOWN)
                elif child.type == "escape_sequence":
                    return None
            return "".join(parts)
        if kind in ("parenthesized_expression", "non_null_expression", "as_expression"):
            return self.evaluate(node.named_children[0], depth + 1) if node.named_children else None
        if kind == "binary_expression":
            operator = text(field(node, "operator"))
            left = self.evaluate(field(node, "left"), depth + 1)
            right = self.evaluate(field(node, "right"), depth + 1)
            if operator == "+":
                return (left or UNKNOWN) + (right or UNKNOWN) if left or right else None
            if operator in ("||", "??") and left and REFERENCE.fullmatch(left) and "@" not in left:
                return left[:-1] + ":" + right + "}" if right and "{" not in right else left
            return None
        if kind in ("identifier", "field_identifier"):
            return self.lookup(node, text(node), depth)
        if kind in ("field_access", "member_expression", "selector_expression"):
            name = text(node)
            if name.startswith("this."):
                return self.lookup(node, name[5:], depth) if name.count(".") == 1 else None
            if name.startswith("process.env.") and re.fullmatch(r"[\w.]+", name):
                return "${" + name[12:] + "}"
            return self.external(name) if re.fullmatch(r"[\w.]+", name) else None
        if kind in ("method_invocation", "call_expression"):
            name = text(field(node, "function"))
            if kind == "method_invocation":
                name = text(field(node, "object")) + "." + text(field(node, "name"))
            args = [a for a in field(node, "arguments").named_children if a.type != "comment"]
            if name == "os.Getenv" and args and (key := self.string(args[0])):
                return "${" + key + "}" if re.fullmatch(r"[\w.-]+", key) else None
            if name in ("String.format", "fmt.Sprintf") and args:
                pattern = self.evaluate(args[0], depth + 1)
                if pattern is None:
                    return None
                values = iter(args[1:])

                def substitute(match):
                    if match[0] == "%%":
                        return "%"
                    item = next(values, None)
                    return (self.evaluate(item, depth + 1) if item else None) or UNKNOWN

                return re.sub(r"%(?:%|[-+# 0-9.]*[a-zA-Z])", substitute, pattern)
            local = name
            if kind == "method_invocation":
                local = name[1:] if name.startswith(".") else name[5:] if name.startswith("this.") else ""
            if re.fullmatch(r"\w+", local):
                return self.helper(local, args, depth)
        return None
