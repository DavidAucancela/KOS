"""Casos de uso del grafo de conocimiento: lectura, plantillas seguras de
consulta y corrección manual (doc 06 §2 Grafo, Sprint 9)."""

from __future__ import annotations

import asyncio
import time
from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from functools import lru_cache
from typing import Any

import networkx as nx  # type: ignore[import-untyped]
from celery import Celery
from neo4j import AsyncDriver

from kos_core.config import Settings
from kos_core.ontology import canonicalize
from kos_core.storage import neo4j as neo4j_storage

# Plantillas seguras de POST /v1/graph/query (doc 06 §2): nada de Cypher libre
# desde el body, solo estas funciones ya validadas.
QUERY_TEMPLATES = (
    "nodes_by_type",
    "neighbors_by_type",
    "most_connected",
    "subgraph",
    "communities",
    "community_members",
)

# La API no importa kos_workers: encola por nombre de task (doc 09 §2), mismo
# patrón que `source_service.enqueue_sync`.
RECOMMEND_TASK_NAME = "kos.recommend_from_graph_update"


@lru_cache(maxsize=4)
def _celery_client(redis_url: str) -> Celery:
    return Celery(broker=redis_url)


def enqueue_recommend(
    settings: Settings, *, node_ids: list[str], relation_ids: list[str], trace_id: str | None
) -> None:
    """Encadena el Recomendador (doc 11 §3) tras una corrección manual de
    grafo — mismo disparador que `kos.graph_sync` usa para el camino
    automático (Sprint 22)."""
    _celery_client(settings.redis_url).send_task(
        RECOMMEND_TASK_NAME,
        kwargs={"node_ids": node_ids, "relation_ids": relation_ids, "trace_id": trace_id},
        queue="default",
    )


async def get_node_with_neighborhood(
    driver: AsyncDriver, node_id: str
) -> tuple[dict[str, Any], list[dict[str, Any]]] | None:
    node = await neo4j_storage.get_node(driver, node_id)
    if node is None:
        return None
    neighbors = await neo4j_storage.get_neighborhood(driver, node_id)
    return node, neighbors


async def find_path(
    driver: AsyncDriver, from_id: str, to_id: str, *, max_hops: int = 4
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    return await neo4j_storage.find_path(driver, from_id, to_id, max_hops=max_hops)


async def nodes_by_type(
    driver: AsyncDriver, node_type: str, *, cursor: str | None, limit: int
) -> tuple[list[dict[str, Any]], str | None]:
    return await neo4j_storage.list_nodes_by_type(driver, node_type, cursor=cursor, limit=limit)


async def neighbors_by_type(
    driver: AsyncDriver, node_id: str, *, limit: int
) -> list[dict[str, Any]]:
    return await neo4j_storage.get_neighborhood(driver, node_id, limit=limit)


async def most_connected(
    driver: AsyncDriver, *, node_type: str | None, limit: int
) -> list[dict[str, Any]]:
    return await neo4j_storage.most_connected_nodes(driver, node_type=node_type, limit=limit)


async def subgraph(
    driver: AsyncDriver, *, node_type: str | None, limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Nodos más conectados + relaciones activas entre ellos (subgrafo inducido,
    doc 06 §2, Sprint 10): lo que necesita la visualización del grafo, sin traer
    vecinos fuera del conjunto mostrado."""
    nodes = await neo4j_storage.most_connected_nodes(driver, node_type=node_type, limit=limit)
    node_ids = [str(node["id"]) for node in nodes]
    relations = await neo4j_storage.subgraph_relations(driver, node_ids)
    return nodes, relations


async def correct_node(
    driver: AsyncDriver,
    node_id: str,
    *,
    canonical_name: str | None,
    node_type: str | None,
    aliases: list[str] | None,
) -> dict[str, Any] | None:
    """Corrección manual (doc 02 §4 regla 5): normaliza `canonical_name` con el
    mismo `canonicalize()` que usa entity resolution, para que el nodo corregido
    siga siendo deduplicable por futuros syncs."""
    normalized = canonicalize(canonical_name) if canonical_name is not None else None
    return await neo4j_storage.update_node(
        driver, node_id, canonical_name=normalized, node_type=node_type, aliases=aliases
    )


async def correct_relation(
    driver: AsyncDriver,
    relation_id: str,
    *,
    relation_type: str | None,
    confidence: float | None,
) -> dict[str, Any] | None:
    return await neo4j_storage.update_relation(
        driver, relation_id, relation_type=relation_type, confidence=confidence
    )


async def reject_relation(driver: AsyncDriver, relation_id: str) -> bool:
    return await neo4j_storage.reject_relation(driver, relation_id)


# --- Vista por comunidades (doc 13 §13) ---------------------------------------

# Notas que enlazan a todo y funden temas distintos (doc 13 §13.7). `note_kind`
# es un atributo genérico del nodo del documento, no una regla de un conector.
COMMUNITY_EXCLUDED_NOTE_KINDS = ("indice",)
COMMUNITY_MIN_SIZE = 5
COMMUNITY_TOP_NODES = 5
COMMUNITY_MAX_LINKS_PER_COMMUNITY = 3
COMMUNITY_CACHE_TTL_SECONDS = 600.0
# Louvain es aleatorio: con semilla fija dos cálculos sobre el mismo grafo dan
# los mismos grupos y el mapa no cambia entre recargas.
COMMUNITY_SEED = 42


@dataclass(frozen=True)
class Community:
    anchor_id: str
    member_ids: tuple[str, ...]  # por grado, de mayor a menor; [0] es el ancla
    type_counts: dict[str, int]


@dataclass(frozen=True)
class CommunityMap:
    communities: list[Community]
    links: list[tuple[str, str, int]]  # (ancla, ancla, peso)
    unclustered: int
    computed_at: datetime
    _by_node: dict[str, int] = field(default_factory=dict, repr=False)

    def community_of(self, node_id: str) -> Community | None:
        index = self._by_node.get(node_id)
        return None if index is None else self.communities[index]


def detect_communities(
    nodes: list[dict[str, Any]],
    edges: list[tuple[str, str]],
    *,
    min_size: int = COMMUNITY_MIN_SIZE,
    max_links_per_community: int = COMMUNITY_MAX_LINKS_PER_COMMUNITY,
) -> CommunityMap:
    """Agrupa el grafo con Louvain (doc 13 §13.3). El peso de un par es cuántas
    aristas lo unen. Los grupos menores que `min_size` no se devuelven: sus
    nodos se cuentan en `unclustered`."""
    node_types = {str(n["id"]): str(n["node_type"]) for n in nodes}
    graph = nx.Graph()
    graph.add_nodes_from(sorted(node_types))
    for source_id, target_id in sorted(edges):
        if source_id not in node_types or target_id not in node_types:
            continue
        if graph.has_edge(source_id, target_id):
            graph[source_id][target_id]["weight"] += 1
        else:
            graph.add_edge(source_id, target_id, weight=1)

    groups = nx.community.louvain_communities(graph, weight="weight", seed=COMMUNITY_SEED)
    communities: list[Community] = []
    unclustered = 0
    for group in groups:
        if len(group) < min_size:
            unclustered += len(group)
            continue
        member_ids = tuple(sorted(group, key=lambda n: (-graph.degree(n), n)))
        communities.append(
            Community(
                anchor_id=member_ids[0],
                member_ids=member_ids,
                type_counts=dict(Counter(node_types[n] for n in member_ids).most_common()),
            )
        )
    communities.sort(key=lambda c: (-len(c.member_ids), c.anchor_id))
    by_node = {n: i for i, c in enumerate(communities) for n in c.member_ids}

    pair_weights: Counter[tuple[int, int]] = Counter()
    for source_id, target_id, data in graph.edges(data=True):
        a, b = by_node.get(source_id), by_node.get(target_id)
        if a is None or b is None or a == b:
            continue
        pair_weights[(min(a, b), max(a, b))] += int(data["weight"])
    # Solo los enlaces más pesados de cada grupo: con todos, el mapa vuelve a
    # ser una bola (doc 13 §13.4).
    kept: set[tuple[int, int]] = set()
    for index in range(len(communities)):
        own = sorted(
            (pair for pair in pair_weights if index in pair),
            key=lambda pair: (-pair_weights[pair], pair),
        )
        kept.update(own[:max_links_per_community])
    links = [
        (communities[a].anchor_id, communities[b].anchor_id, pair_weights[(a, b)])
        for a, b in sorted(kept, key=lambda pair: (-pair_weights[pair], pair))
    ]
    return CommunityMap(
        communities=communities,
        links=links,
        unclustered=unclustered,
        computed_at=datetime.now(UTC),
        _by_node=by_node,
    )


_community_cache: tuple[float, CommunityMap] | None = None


def clear_community_cache() -> None:
    global _community_cache
    _community_cache = None


async def communities(
    driver: AsyncDriver, settings: Settings, *, refresh: bool = False
) -> CommunityMap:
    """Mapa de comunidades, guardado en memoria del proceso durante
    `COMMUNITY_CACHE_TTL_SECONDS` (doc 13 §13.3). Louvain corre en un hilo para
    no bloquear el event loop (~0,4 s sobre el grafo real)."""
    global _community_cache
    now = time.monotonic()
    if (
        not refresh
        and _community_cache is not None
        and now - _community_cache[0] < COMMUNITY_CACHE_TTL_SECONDS
    ):
        return _community_cache[1]
    nodes, edges = await neo4j_storage.community_graph(
        driver,
        excluded_relation_sources=list(settings.kos_graph_community_excluded_relation_sources),
        excluded_note_kinds=list(COMMUNITY_EXCLUDED_NOTE_KINDS),
    )
    result = await asyncio.to_thread(detect_communities, nodes, edges)
    _community_cache = (now, result)
    return result


async def community_overview(
    driver: AsyncDriver, settings: Settings, *, refresh: bool = False
) -> tuple[CommunityMap, dict[str, dict[str, Any]]]:
    """El mapa más los nodos completos de los `top_nodes` de cada grupo, en una
    sola lectura."""
    result = await communities(driver, settings, refresh=refresh)
    top_ids = [n for c in result.communities for n in c.member_ids[:COMMUNITY_TOP_NODES]]
    records = await neo4j_storage.get_nodes(driver, top_ids)
    return result, {str(r["id"]): r for r in records}


async def community_members(
    driver: AsyncDriver, settings: Settings, node_id: str, *, limit: int
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    """Miembros de mayor grado del grupo al que pertenece `node_id` y las
    relaciones activas entre ellos, con la misma forma que `subgraph`. `None`
    si el nodo no está en ningún grupo (p. ej. tras recalcular)."""
    community = (await communities(driver, settings)).community_of(node_id)
    if community is None:
        return None
    member_ids = list(community.member_ids[:limit])
    records: dict[str, dict[str, Any]] = {
        str(r["id"]): r for r in await neo4j_storage.get_nodes(driver, member_ids)
    }
    nodes: list[dict[str, Any]] = [records[n] for n in member_ids if n in records]
    relations = await neo4j_storage.subgraph_relations(driver, [str(n["id"]) for n in nodes])
    return nodes, list(relations)
