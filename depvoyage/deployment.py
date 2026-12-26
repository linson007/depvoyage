"""Read static names and selectors from deployment YAML without constructing objects."""

import json
import re
from collections import defaultdict
from pathlib import PurePosixPath

NAME = re.compile(r"[a-z0-9][a-z0-9.-]*")
COMPOSE = {"docker-compose.yml", "docker-compose.yaml", "compose.yml", "compose.yaml"}


def manifest(path):
    file = PurePosixPath(path)
    return file.name in COMPOSE or (
        file.suffix in (".yaml", ".yml")
        and bool(set(file.parts[:-1]) & {"k8s", "kubernetes", "kubernetes-manifests"})
    )


def read(path, source, ports):
    import yaml

    def mapping(node):
        if not isinstance(node, yaml.MappingNode):
            return {}
        result = {}
        for k, v in node.value:
            if not isinstance(k, yaml.ScalarNode) or k.value in result:
                return {}
            result[k.value] = v
        return result

    def sequence(node):
        return node.value if isinstance(node, yaml.SequenceNode) else ()

    def scalar(node):
        return node.value if isinstance(node, yaml.ScalarNode) else ""

    def labels(node):
        items = mapping(node)
        if not items or any(
            not re.fullmatch(r"[\w./-]+", k) or not re.fullmatch(r"[\w.-]+", scalar(v))
            for k, v in items.items()
        ):
            return {}
        return {k: scalar(v) for k, v in items.items()}

    def variable(name, value, workload, line):
        """Keep service URLs and topics only. Never retain another environment value."""
        from depvoyage.extractors import destination, setting

        kind = setting(name) if re.fullmatch(r"[A-Za-z_]\w*", name) else None
        target = destination(path, kind, value) if kind and "$" not in value else None
        if target:
            ports.append((json.dumps([name, workload]), "svc_env", target, line))

    try:
        docs = list(yaml.compose_all(source, Loader=yaml.BaseLoader))
    except yaml.YAMLError as exc:
        raise ValueError("Malformed deployment YAML") from exc
    edges = []
    for doc in docs:
        data = mapping(doc)
        if PurePosixPath(path).name in COMPOSE:
            for key, value in mapping(data.get("services")).items():
                service = mapping(value)
                environment = service.get("environment")
                entries = list(mapping(environment).items())
                for item in sequence(environment):
                    name, sep, value = scalar(item).partition("=")
                    if sep:
                        entries.append((name, item))
                for name, item in entries:
                    value = (
                        scalar(item).partition("=")[2]
                        if isinstance(environment, yaml.SequenceNode)
                        else scalar(item)
                    )
                    variable(name, value, key, item.start_mark.line + 1)
                host = scalar(service.get("hostname"))
                if host == key and NAME.fullmatch(host):
                    ports.append((host, "deploy_host", host, service["hostname"].start_mark.line + 1))
            continue
        meta = mapping(data.get("metadata"))
        kind = scalar(data.get("kind"))
        namespace = scalar(meta["namespace"]) if "namespace" in meta else "default"
        name = scalar(meta.get("name"))
        if not NAME.fullmatch(namespace) or not NAME.fullmatch(name):
            continue
        spec = mapping(data.get("spec"))
        repo = path.partition("/")[0]
        scope = repo + "/" + namespace
        node = f"k8s:{scope}/{kind}/{name}"
        line = meta["name"].start_mark.line + 1
        if kind == "Service" and scalar(data.get("apiVersion")) == "v1":
            if scalar(spec.get("type")) == "ExternalName":
                continue
            selector = labels(spec.get("selector"))
            if selector:
                ports.append((json.dumps(selector, sort_keys=True), "deploy_selector", node, line))
                for item in sequence(spec.get("ports")):
                    fields = mapping(item)
                    port = scalar(fields.get("port"))
                    if (
                        re.fullmatch(r"[1-9][0-9]{0,4}", port)
                        and int(port) <= 65535
                        and scalar(fields.get("protocol")) in ("", "TCP")
                    ):
                        edges.append(
                            (
                                f"k8s-dns:{repo}/{name}.{namespace}.svc:{port}",
                                "service_dns",
                                node,
                                fields["port"].start_mark.line + 1,
                            )
                        )
        elif (
            kind in ("Deployment", "StatefulSet", "DaemonSet") and scalar(data.get("apiVersion")) == "apps/v1"
        ):
            template = mapping(spec.get("template"))
            values = labels(mapping(template.get("metadata")).get("labels"))
            if values:
                ports.append((json.dumps(values, sort_keys=True), "deploy_workload", node, line))
                for container in sequence(mapping(template.get("spec")).get("containers")):
                    for entry in sequence(mapping(container).get("env")):
                        env = mapping(entry)
                        if "value" in env and "valueFrom" not in env:
                            variable(
                                scalar(env.get("name")),
                                scalar(env["value"]),
                                name,
                                env["value"].start_mark.line + 1,
                            )
                        if not scalar(env.get("name")).endswith(("_ADDR", "_ADDRESS")) or "valueFrom" in env:
                            continue
                        addr = re.fullmatch(
                            r"([a-z0-9-]+)(?:\.([a-z0-9-]+)(?:\.svc(?:\.cluster\.local)?)?)?:([1-9][0-9]{0,4})",
                            scalar(env.get("value")),
                        )
                        if addr and int(addr[3]) <= 65535:
                            target = f"k8s-dns:{repo}/{addr[1]}.{addr[2] or namespace}.svc:{addr[3]}"
                            edges.append(
                                (node, "configured_address", target, env["value"].start_mark.line + 1)
                            )
    return edges


def resolve(db, scopes=None):
    """A selector can only join workloads in its repository and namespace."""
    if scopes is None or len(scopes) > 32:
        resolve_scope(db)
    else:
        for scope in sorted(scopes):
            resolve_scope(db, scope)


def resolve_scope(db, scope=None):
    params = () if scope is None else (scope + "/", scope + "0")
    db.execute(
        "DELETE FROM edges WHERE rel='selects_workload'" + (" AND src>=? AND src<?" if params else ""), params
    )
    services = []
    locations = {}
    workloads = defaultdict(set)
    duplicates = set()
    seen = set()
    for path, role, symbol, node, line in db.execute(
        "SELECT path,role,symbol,node,line FROM bindings WHERE role GLOB 'deploy_*' AND role!='deploy_host'"
        + (" AND node>=? AND node<?" if params else ""),
        params,
    ):
        scope = node.rsplit("/", 2)[0]
        if node in seen:
            duplicates.add(node)
        seen.add(node)
        pairs = json.loads(symbol).items()
        if role == "deploy_selector":
            services.append((path, scope, node, pairs, line))
        else:
            locations[node] = (path, line)
            for pair in pairs:
                workloads[scope, pair].add(node)
    for path, scope, node, pairs, line in services:
        if node in duplicates:
            continue
        matches = set.intersection(*(workloads[scope, pair] for pair in pairs))
        for match in sorted(matches - duplicates):
            path, line = locations[match]
            db.execute("INSERT INTO edges VALUES(?,?,?,?,?)", (path, node, "selects_workload", match, line))
