"""Optional offline knowledge providers. Never execute or import provider code."""

from .formats import Graphify, Provider, Relationship, Repowise
from .store import evidence, health, ingest, neighbors, search

__all__ = [
    "Graphify",
    "Provider",
    "Relationship",
    "Repowise",
    "evidence",
    "health",
    "ingest",
    "neighbors",
    "search",
]


class KnowledgeProvider:
    """Read façade for any supported projection on a caller-scoped connection."""

    def __init__(self, db, mode="combined"):
        from depvoyage.planning import MODES

        if mode not in MODES:
            raise ValueError("Unknown provider mode")
        self.db = db
        self.mode = mode

    def search(self, query):
        return self.dependencies(query, depth=1)

    def dependencies(self, query, depth=3, direction="both"):
        from depvoyage import graph

        return graph.run(
            self.db, "explore_dependencies", query=query, depth=depth, direction=direction, mode=self.mode
        )

    def impact(self, requirement, **options):
        from depvoyage import graph

        return graph.run(self.db, "plan_business_change", requirement=requirement, mode=self.mode, **options)

    def evidence(self, citation):
        from depvoyage import graph

        if citation["provider"] == "native":
            return graph.run(
                self.db, "get_evidence", **{key: citation[key] for key in ("path", "line", "digest")}
            )
        return graph.run(self.db, "provider_evidence", key=citation["key"])

    def health(self):
        from depvoyage import graph

        return graph.run(self.db, "provider_status")


__all__.append("KnowledgeProvider")
