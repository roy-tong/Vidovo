from __future__ import annotations

from agent360.spatial.graph import SpatialGraph, analysis_cache_key
from uep.project import UEPProject

NAMESPACE = "org.ovolab.vidovo"


def load_or_build_graph(project: UEPProject, graph: SpatialGraph, builder) -> SpatialGraph:
    cache_key = analysis_cache_key(graph)
    try:
        latest = project.read_extension(NAMESPACE, "spatial_graph_latest")
    except (FileNotFoundError, ValueError):
        latest = None
    if latest and latest["analysis_cache_key"] == cache_key:
        return SpatialGraph.model_validate(project.read_extension(NAMESPACE, latest["document_id"]))
    built = builder()
    document_id = f"spatial_graph_r{built.graph_revision}"
    project.save_extension(NAMESPACE, document_id, built.model_dump(mode="json", by_alias=True))
    project.save_extension(
        NAMESPACE,
        "spatial_graph_latest",
        {
            "graph_id": built.graph_id,
            "graph_revision": built.graph_revision,
            "document_id": document_id,
            "analysis_cache_key": analysis_cache_key(built),
        },
    )
    return built
