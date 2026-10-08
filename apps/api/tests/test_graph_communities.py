"""Vista por comunidades del grafo (doc 13 §13): el agrupamiento puro
(`detect_communities`) y la caché de `communities`, sin Neo4j real."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

import pytest

from kos_api.services import graph_service
from kos_core.config import Settings
from kos_core.storage import neo4j as neo4j_storage


def _clique(
    prefix: str, size: int, node_type: str = "Technology"
) -> tuple[list[dict[str, Any]], list[tuple[str, str]]]:
    ids = [f"{prefix}{i}" for i in range(size)]
    nodes = [{"id": n, "node_type": node_type} for n in ids]
    edges = [(a, b) for i, a in enumerate(ids) for b in ids[i + 1 :]]
    return nodes, edges


@pytest.fixture(autouse=True)
def _clean_cache() -> Iterator[None]:
    graph_service.clear_community_cache()
    yield
    graph_service.clear_community_cache()


def test_dos_cliques_unidas_por_una_arista_dan_dos_comunidades() -> None:
    nodes_a, edges_a = _clique("a", 6)
    nodes_b, edges_b = _clique("b", 6, node_type="Concept")
    result = graph_service.detect_communities(nodes_a + nodes_b, edges_a + edges_b + [("a0", "b0")])

    assert len(result.communities) == 2
    members = sorted(set(c.member_ids) for c in result.communities)
    assert members == sorted([{f"a{i}" for i in range(6)}, {f"b{i}" for i in range(6)}])
    # El ancla es el nodo de mayor grado: el que tiene la arista puente.
    assert {c.anchor_id for c in result.communities} == {"a0", "b0"}
    assert result.links == [("a0", "b0", 1)] or result.links == [("b0", "a0", 1)]
    assert result.community_of("a3") is not None
    assert result.community_of("a3").anchor_id == "a0"  # type: ignore[union-attr]
    concept = next(c for c in result.communities if c.anchor_id == "b0")
    assert concept.type_counts == {"Concept": 6}


def test_grupos_chicos_y_nodos_sueltos_van_a_unclustered() -> None:
    nodes, edges = _clique("a", 6)
    nodes += [{"id": "x", "node_type": "Concept"}, {"id": "y", "node_type": "Concept"}]
    edges += [("x", "y")]
    result = graph_service.detect_communities(nodes, edges)

    assert len(result.communities) == 1
    assert result.unclustered == 2
    assert result.community_of("x") is None


def test_aristas_paralelas_suman_peso_y_se_ignoran_extremos_desconocidos() -> None:
    nodes_a, edges_a = _clique("a", 8)
    nodes_b, edges_b = _clique("b", 8)
    bridge = [("a0", "b0")] * 3
    result = graph_service.detect_communities(
        nodes_a + nodes_b, edges_a + edges_b + bridge + [("a1", "fantasma")]
    )
    assert len(result.communities) == 2
    assert [w for _, _, w in result.links] == [3]


def test_el_resultado_es_estable_entre_calculos() -> None:
    nodes_a, edges_a = _clique("a", 7)
    nodes_b, edges_b = _clique("b", 7)
    nodes, edges = nodes_a + nodes_b, edges_a + edges_b + [("a1", "b2"), ("a3", "b4")]
    first = graph_service.detect_communities(nodes, edges)
    second = graph_service.detect_communities(list(reversed(nodes)), list(reversed(edges)))
    assert [c.member_ids for c in first.communities] == [c.member_ids for c in second.communities]


async def test_communities_usa_cache_y_pasa_las_exclusiones(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, Any]] = []

    async def fake_community_graph(driver: Any, **kwargs: Any) -> Any:
        calls.append(kwargs)
        return _clique("a", 5)

    monkeypatch.setattr(neo4j_storage, "community_graph", fake_community_graph)
    settings = Settings(kos_graph_community_excluded_relation_sources=["conector.etiqueta"])

    first = await graph_service.communities(object(), settings)  # type: ignore[arg-type]
    second = await graph_service.communities(object(), settings)  # type: ignore[arg-type]
    assert first is second
    assert len(calls) == 1
    assert calls[0] == {
        "excluded_relation_sources": ["conector.etiqueta"],
        "excluded_note_kinds": ["indice"],
    }

    await graph_service.communities(object(), settings, refresh=True)  # type: ignore[arg-type]
    assert len(calls) == 2
