"""Resolve local OpenAPI operations without loading project code or remote references."""

import re
from urllib.parse import urlsplit


def operation(path, name):
    prefix = path.partition("/")[0] if "/" in path else "."
    return f"operation:{prefix}/{name}"


def openapi(path, source):
    import yaml

    def mapping(obj):
        if not isinstance(obj, yaml.MappingNode):
            return {}
        return {key.value: value for key, value in obj.value if isinstance(key, yaml.ScalarNode)}

    def scalar(obj):
        return obj.value if isinstance(obj, yaml.ScalarNode) else ""

    try:
        root = mapping(yaml.compose(source, Loader=yaml.BaseLoader))
    except yaml.YAMLError as exc:
        raise ValueError("Malformed OpenAPI document") from exc
    if not scalar(root.get("openapi")).startswith("3."):
        return
    schemas = mapping(mapping(root.get("components")).get("schemas"))

    def reference(owner, kind, schema):
        ref = mapping(schema).get("$ref")
        value = scalar(ref)
        prefix = "#/components/schemas/"
        if value.startswith(prefix) and value[len(prefix) :] in schemas:
            yield owner, kind, f"schema:{path}#{value[len(prefix) :]}", ref.start_mark.line + 1

    for title, definition in schemas.items():
        schema = f"schema:{path}#{title}"
        parts = [definition]
        mixins = mapping(definition).get("allOf")
        if isinstance(mixins, yaml.SequenceNode):
            parts.extend(mixins.value)
        for part in parts:
            yield from reference(schema, "includes_schema", part)
            fields = mapping(part)
            properties = fields.get("properties")
            if not isinstance(properties, yaml.MappingNode):
                continue
            required = fields.get("required")
            names = {scalar(n): n for n in required.value} if isinstance(required, yaml.SequenceNode) else {}
            for key, prop in properties.value:
                name = scalar(key)
                if not name:
                    continue
                identifier = f"field:{path}#{title}.{name}"
                yield schema, "declares_field", identifier, key.start_mark.line + 1
                if name in names:
                    yield schema, "requires_field", identifier, names[name].start_mark.line + 1
                value = mapping(prop).get("type")
                if scalar(value):
                    yield identifier, "declares_type", "type:" + scalar(value), value.start_mark.line + 1

    for route, path_item in mapping(root.get("paths")).items():
        if not route.startswith("/"):
            continue
        template = re.sub(r"\{[^/{}]+\}", "{}", route)
        item = mapping(path_item)
        for verb, spec in item.items():
            if verb not in ("get", "post", "put", "delete", "patch"):
                continue
            definition = mapping(spec)
            key = definition.get("operationId")
            name = scalar(key)
            servers = definition.get("servers", item.get("servers", root.get("servers")))
            if name:
                body = mapping(definition.get("requestBody"))
                media = mapping(mapping(body.get("content")).get("application/json"))
                yield from reference(operation(path, name), "accepts_body", media.get("schema"))
            line = spec.start_mark.line + 1
            target = operation(path, name or verb.upper() + " " + template)
            entries = servers.value if isinstance(servers, yaml.SequenceNode) else []
            if not entries:
                yield f"contract-route:{path}#{verb.upper()} {template}", "defines_operation", target, line
            for server in entries:
                base = scalar(mapping(server).get("url")) or ""
                url = urlsplit(base)
                if not url.scheme and not url.netloc:
                    yield (
                        f"contract-route:{path}#{verb.upper()} {url.path.rstrip('/')}{template}",
                        "defines_operation",
                        target,
                        line,
                    )
                if (
                    url.scheme in ("http", "https")
                    and url.hostname
                    and url.username is None
                    and not url.query
                    and not url.fragment
                    and "{" not in base
                ):
                    http = f"http:{verb.upper()} {base.rstrip('/')}{template}"
                    yield http, "defines_operation", target, key.start_mark.line + 1 if key else line
