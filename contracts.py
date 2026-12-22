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
            if not name or not isinstance(servers, yaml.SequenceNode):
                continue
            for server in servers.value:
                base = scalar(mapping(server).get("url"))
                url = urlsplit(base)
                if (
                    url.scheme in ("http", "https")
                    and url.hostname
                    and url.username is None
                    and not url.query
                    and not url.fragment
                    and "{" not in base
                ):
                    http = f"http:{verb.upper()} {base.rstrip('/')}{template}"
                    yield http, "defines_operation", operation(path, name), key.start_mark.line + 1
