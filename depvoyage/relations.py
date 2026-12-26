"""Shared edge semantics for traversal, provenance, refresh and contract review."""

PUBLISHERS = {"publishes", "declared_publish", "observed_publish"}
SUBSCRIBERS = {"consumes", "declared_consume", "observed_consume"}
TABLE_READS = {"reads_table", "declared_read", "observed_read"}
TABLE_WRITES = {"writes_table", "declared_write", "observed_write"}
OBSERVATIONS = {"observed_call", "observed_publish", "observed_consume", "observed_read", "observed_write"}
REVERSE = SUBSCRIBERS | {"handles", "mentions", "java_overrides"}
PROVENANCE = {
    "scip_calls": "compiler",
    "scip_references": "compiler",
    "scip_defined_in": "compiler",
    "scip_implemented_by": "compiler",
    "py_receiver": "inferred",
    "type_check": "inferred",
    "imports_symbol": "declared",
    "go_http_handler": "inferred",
    "java_http": "inferred",
    "configured_address": "configuration",
    "service_dns": "configuration",
    "selects_workload": "inferred",
    "ts_workflow": "inferred",
    "feign_calls": "inferred",
    "webclient_calls": "inferred",
    "application_name": "configuration",
    "cloud_context": "configuration",
    "cloud_profile_context": "configuration",
    "http_handler": "inferred",
    "http_client": "inferred",
    "spring_handler": "inferred",
    "declares_rpc": "contract",
    "declares_avro": "contract",
    **{key: "declared" for key in ("provided_by", "depends_on", "provides_version", "requests_version")},
    "grpc_calls": "inferred",
    "grpc_handler": "inferred",
    "grpc_go_handler": "inferred",
    **{key: "compiler" for key in ("ts_calls", "ts_flows", "ts_controls", "ts_returns", "ts_http")},
    **{
        key: "contract"
        for key in (
            "defines_operation",
            "includes_schema",
            "declares_field",
            "requires_field",
            "accepts_body",
            "declares_type",
        )
    },
    **{key: "compiler" for key in ("java_calls", "java_flows", "java_returns", "java_overrides")},
    **{key: "compiler" for key in ("uses_symbol", "defined_in")},
    "internally_calls": "inferred",
    **{key: "compiler" for key in ("go_calls", "go_flows", "go_returns")},
    "implemented_by": "inferred",
    "mentions": "documented",
    **{key: "observed" for key in OBSERVATIONS},
    "declared_publish": "declared",
    "declared_consume": "declared",
    "declared_read": "declared",
    "declared_write": "declared",
    "declared_call": "declared",
    "resolves_to": "configuration",
    "timeout_for": "configuration",
    "timeout_value": "configuration",
    **{key: "declared" for key in ("blocks", "supports", "owned_by")},
    "alias": "declared",
    "implements": "declared",
    "requires": "declared",
    "constraint": "declared",
    "maps_to": "declared",
}
# For each relation, record which side depends on the other.
SOURCE_DEPENDS = {
    "calls",
    "py_calls",
    "py_receiver",
    "imports_symbol",
    "ts_calls",
    "java_calls",
    "go_calls",
    "uses_symbol",
    "defined_in",
    "internally_calls",
    "http_client",
    "http_handler",
    "spring_handler",
    "go_http_handler",
    "grpc_calls",
    "grpc_handler",
    "grpc_go_handler",
    "feign_calls",
    "webclient_calls",
    *SUBSCRIBERS,
    "observed_call",
    "declared_call",
    "depends_on",
    "requests_version",
    "provided_by",
    "accepts_body",
    "defines_operation",
    "declares_field",
    "includes_schema",
    "ts_http",
    *TABLE_READS,
    "uses_operation",
    "resolves_field",
    "implements",
    "resolves_to",
}
TARGET_DEPENDS = {
    "handles",
    *PUBLISHERS,
    "declares_rpc",
    "maps_to",
    *TABLE_WRITES,
    "resolves_to",
    "defines_table",
    "java_overrides",
}
# These rows describe the provider, so they never add an affected service.
PROVIDER = {
    "http_handler",
    "spring_handler",
    "go_http_handler",
    "grpc_handler",
    "grpc_go_handler",
    "provided_by",
    "defined_in",
    "declares_field",
    "includes_schema",
    "accepts_body",
    "defines_operation",
    "resolves_field",
    "implements",
    "resolves_to",
}
REMOVED = {
    "cloud_context": "removed_context_path",
    "cloud_profile_context": "removed_context_path",
    "accepts_body": "removed_body",
    "includes_schema": "removed_schema_link",
    "requires": "removed_requirement",
    "owned_by": "removed_owner",
    "alias": "removed_alias",
    "feign_calls": "removed_feign_target",
    "webclient_calls": "removed_webclient_target",
    "grpc_handler": "removed_rpc_handler",
    "grpc_go_handler": "removed_rpc_handler",
    "depends_on": "removed_dependency",
    "handles": "removed_route",
    "defines_operation": "removed_operation",
    "declares_field": "removed_field",
    "consumes": "removed_subscription",
    "publishes": "removed_publisher",
    "declares_rpc": "removed_rpc",
    "declares_avro": "removed_avro_record",
}
ADDED = {
    "cloud_context": "added_context_path",
    "cloud_profile_context": "added_context_path",
    "declares_field": "added_field",
    "requires": "added_requirement",
    "owned_by": "added_owner",
    "accepts_body": "added_body",
    "includes_schema": "added_schema_link",
    "alias": "added_alias",
    "feign_calls": "added_feign_target",
    "webclient_calls": "added_webclient_target",
    "grpc_handler": "added_rpc_handler",
    "grpc_go_handler": "added_rpc_handler",
    "depends_on": "added_dependency",
    "requires_field": "required_field",
    "blocks": "policy_block",
}


def families(roles, relations) -> set[str]:
    """Invalidate joins on both removal and insertion of their input facts."""
    result = set()
    for role in roles:
        if role.startswith("rpc_"):
            result.add("rpc")
        if role.startswith("kit_") or role == "deploy_host":
            result.add("go")
        if role.startswith("deploy_"):
            result.add("deployment")
        if role in (
            "definition",
            "reexport",
            "py_calls",
            "alias_definition",
            "package_definition",
            "imports_symbol",
            "py_receiver",
            "type_check",
            "py_argument",
            "py_result",
        ):
            result.add("python")
        if role == "http_route":
            result.update(("http", "spring"))
        if role == "svc_declared":
            result.add("spring")
        if role.startswith("svc_") or role == "deploy_selector":
            result.update(("http", "topics"))
    for rel in relations:
        if rel in ("cloud_context", "cloud_profile_context"):
            result.update(("http", "spring"))
        if rel.startswith("calls_") or rel in ("handles", "context_path"):
            result.add("http")
        if rel in ("handles", "context_path", "application_name"):
            result.add("spring")
        if rel in ("application_name", "resolves_to", "feign_calls", "webclient_calls"):
            result.add("http")
        if rel in ("publishes", "consumes", "resolves_to", "reads_table", "writes_table", "defines_table"):
            result.add("topics")
    return result
