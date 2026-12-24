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
                if len(values) == 1 and values[0] is not None:
                    return self.evaluate(values[0], depth + 1)
                return None
        return self.external(name)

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
        return None
