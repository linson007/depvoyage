"""Read-only contract retirement preview for a proposed business change."""

from depvoyage import change_evidence, impact
from depvoyage.services import Catalog

DECLARATIONS = {
    "route": "handles",
    "scoped-route": "handles",
    "topic": "publishes",
    "field": "declares_field",
}


def preview(db, node, depth, evidence):
    kind, _, name = node.partition(":")
    if kind not in DECLARATIONS or not name.strip():
        raise ValueError("Choose an exact route:, scoped-route:, topic: or field: node")
    catalog = Catalog(db)
    providers = []
    seeds = {node}
    for path, line, digest, src in db.execute(
        """SELECT DISTINCT path,line,digest,src FROM edges JOIN files USING(path)
           WHERE dst=? AND rel=? ORDER BY path,line LIMIT 21""",
        (node, DECLARATIONS[kind]),
    ):
        seeds.update(change_evidence.contract_nodes(db, path, src, DECLARATIONS[kind], node, line))
        providers.append(
            dict(
                path=path,
                line=line,
                digest=digest,
                service=catalog.service(path),
                owners=catalog.owners(path)[0],
            )
        )
    required = [
        dict(path=p, line=line, digest=digest)
        for p, line, digest in db.execute(
            """SELECT DISTINCT path,line,digest FROM edges JOIN files USING(path)
               WHERE dst=? AND rel='requires_field' ORDER BY path,line LIMIT 21""",
            (node,),
        )
    ]
    # Use the matched providers as the origin so callers in the same checkout stay local.
    selected = [node, *sorted(seeds - {node})[:99]]
    report = impact.summarize(db, selected, depth=depth, origin=[p["path"] for p in providers], limit=50)
    gaps = list(report["analysis"]["warnings"])
    if len(seeds) > len(selected):
        gaps.append("alias_limit")
    if not providers:
        gaps.append("no_visible_declaration")
    if len(providers) > 1:
        gaps.append("multiple_declarations")
    if len(providers) > 20 or len(required) > 20:
        gaps.append("evidence_limit")
    if report["next_offset"] is not None:
        gaps.append("more_consumers")
    connected = any(node in (e["source"], e["target"]) for e in evidence)
    if not connected:
        gaps.append("outside_requirement_evidence")
    if kind == "field":
        gaps.append("field_usage_incomplete")
    affected = report["totals"]["files"] + report["totals"]["own_service_files"]
    if not affected:
        gaps.append("no_visible_consumers")
    status = "required_field" if required else "review_consumers" if affected and providers else "unknown"
    return dict(
        node=node,
        status=status,
        providers=providers[:20],
        nodes=selected,
        required_by=required[:20],
        impact=report,
        in_requirement_evidence=connected,
        gaps=gaps,
        scope="Current visible links to the exact candidate. Verify aliases, replacement contracts and dynamic clients before removal.",
    )
