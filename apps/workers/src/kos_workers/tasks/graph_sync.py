"""Task de sincronización al grafo (Sprint 6, doc 05 §3-4): `document.parsed` → Neo4j.

Encadenada tras `kos.enrich_document` (mismo patrón de encadenado que
`kos.embed_document` → `kos.enrich_document`, ver `tasks/embed.py`/`tasks/enrich.py`).
Corre s7 (entidades) → s8 (relaciones) → s9 (confianza) llamando al LLM real de
forma directamente asíncrona (igual que `tasks/enrich.py` hace con el resumen: no
pasa por el factory `make_X_stage`, que es sync y solo existe para tests/pipeline
puro — aquí se reutilizan `build_*_prompt`/`parse_*_response` directamente).
s7/s8 corren una vez por chunk, no sobre el documento completo truncado (doc 12
§5) — la misma entidad/relación propuesta por más de un chunk se mergea antes
de la resolución (`_merge_entities_by_canonical_name`/`_merge_relations_by_triple`).

Entity resolution (doc 05 §4, 5 pasos) resuelve cada entidad candidata contra lo
que ya existe en Neo4j y persiste con `kos_core.storage.neo4j`. Idempotente por
diseño de MERGE (doc 02 §4, ADR-0003): re-correr el mismo documento re-mergea los
mismos nodos/relaciones (el doc_id se une a `sources`, no se duplica).
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from kos_core.config import get_settings
from kos_core.llm.factory import make_embedding_client
from kos_core.llm.ollama import OllamaLLMClient
from kos_core.ontology import canonicalize
from kos_core.schemas import EntityCandidate, ParsedDocument, RelationCandidate
from kos_core.storage import neo4j as neo4j_storage
from kos_core.storage.postgres import (
    chunks_table,
    cooccurring_node_pairs,
    create_engine,
    docs_sharing_keywords,
    documents_table,
    get_document,
    resolve_note_targets,
    set_chunk_entity_node_ids,
    similar_nodes,
    upsert_node_embedding,
)
from kos_workers.celery_app import app
from kos_workers.pipeline._json_utils import EXTRACTION_MAX_TOKENS, extraction_problem
from kos_workers.pipeline.entity_variants import differs_only_in_digits, plural_variants
from kos_workers.pipeline.extraction_text import normalize_for_extraction
from kos_workers.pipeline.note_kind import (
    APUNTE,
    INDICE,
    allows_entity,
    allows_relation,
    classify_note,
    extraction_policy,
)
from kos_workers.pipeline.s7_entities import ENTITIES_SYSTEM, build_entities_prompt
from kos_workers.pipeline.s7_entities import parse_entities_response as parse_entities
from kos_workers.pipeline.s8_relations import RELATIONS_SYSTEM, build_relations_prompt
from kos_workers.pipeline.s8_relations import parse_relations_response as parse_relations
from kos_workers.pipeline.s9_confidence import ALIAS_BOOST, apply_confidence_rules
from kos_workers.pipeline.structural import (
    BY_NOTE_ENTITY,
    BY_SHARED_TAG,
    BY_WIKILINK,
    NOTE_ENTITY_CONFIDENCE,
    SHARED_TAG_CONFIDENCE,
    WIKILINK_CONFIDENCE,
    frontmatter_edges,
)

# doc 12 §10.4.4: tope de notas hermanas por tag compartido, para no generar un
# componente completo por cada tag masivo (mismo criterio que MAX_CHUNKS_PER_RUN
# en cross_doc_relations.py).
MAX_SHARED_TAG_SIBLINGS = 10

# doc 12 §10.5: umbrales de la pasada incremental de co-ocurrencia disparada por
# cada graph_sync. K=3 chunks, en ≥2 documentos distintos.
COOCCURRENCE_MIN_CHUNKS = 3
COOCCURRENCE_MIN_DOCS = 2
COOCCURRENCE_MAX_PAIRS = 200

# Banda amplia para generar candidatos (doc 12 §3) — el veredicto final lo da
# el LLM (`merge_verdict`), no este score solo; reemplaza el umbral único
# `SIMILARITY_THRESHOLD = 0.9` que antes filtraba paráfrasis razonables antes
# de siquiera llegar al veredicto.
SIMILARITY_CANDIDATE_FLOOR = 0.75

# doc 16 §3.1: procedencia de lo que extrae el LLM. `_async_graph_sync` la
# completa con el modelo real (`llm@llama3.2:latest`); este es el valor de las
# llamadas que no lo informan (tests, scripts).
LLM_EXTRACTED_BY = "llm"

# doc 16 §3.1: relaciones con dirección significativa. Si la inversa ya existe,
# ninguna de las dos se sostiene y ambas pasan a `RELATED_TO`.
DIRECTIONAL_RELATIONS = frozenset({"PREREQUISITE_OF"})
CYCLE_FALLBACK_RELATION = "RELATED_TO"
logger = logging.getLogger(__name__)

# Desde este largo, una nota sin ninguna entidad se anota como problema de extracción.
LONG_NOTE_CHARS = 1000

AsyncGenerate = Callable[[str], Awaitable[str]]
AsyncEmbed = Callable[[list[str]], Awaitable[list[list[float]]]]
MergeVerdict = Callable[[str, str], Awaitable[bool]]


async def _load_document_chunks(
    engine: AsyncEngine, doc_id: uuid.UUID
) -> tuple[str, list[tuple[uuid.UUID, str]]] | None:
    """(title, [(chunk_id, text), ...]) — doc 12 §5: cada chunk se extrae por
    separado en vez de truncar el documento completo a 8000 caracteres."""
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    select(documents_table.c.title).where(documents_table.c.doc_id == doc_id)
                )
            )
            .mappings()
            .first()
        )
        if row is None:
            return None
        chunk_rows = (
            await conn.execute(
                select(chunks_table.c.chunk_id, chunks_table.c.text)
                .where(chunks_table.c.doc_id == doc_id)
                .order_by(chunks_table.c.position)
            )
        ).all()
    chunks = [(chunk_row.chunk_id, chunk_row.text) for chunk_row in chunk_rows]
    return row["title"] or "", chunks


async def _default_merge_verdict(generate: AsyncGenerate, name_a: str, name_b: str) -> bool:
    """Veredicto del LLM para similitud >0.9 pero sin match exacto (doc 05 §4 paso 3)."""
    prompt = (
        f'¿"{name_a}" y "{name_b}" se refieren a la misma entidad? Responde SOLO '
        'JSON: {"same": true} o {"same": false}.'
    )
    try:
        data = json.loads(await generate(prompt))
        return bool(data.get("same", False))
    except (json.JSONDecodeError, AttributeError):
        return False  # ambiguo → no fusionar (más seguro que un merge incorrecto)


def llm_extracted_by(model: str) -> str:
    """Etiqueta `extracted_by` de lo que extrae el LLM (doc 16 §3.1)."""
    return f"{LLM_EXTRACTED_BY}@{model}"


async def merge_llm_relation(
    driver: Any,
    *,
    source_id: str,
    relation_type: str,
    target_id: str,
    confidence: float,
    sources: list[str],
    source_confidences: list[float] | None,
    extracted_by: str,
) -> str:
    """Escribe una relación propuesta por el LLM aplicando la regla de ciclos de
    doc 16 §3.1. Devuelve el tipo con el que quedó escrita."""
    if relation_type in DIRECTIONAL_RELATIONS and await neo4j_storage.relation_exists(
        driver, source_id=target_id, relation_type=relation_type, target_id=source_id
    ):
        await neo4j_storage.demote_relation(
            driver,
            source_id=target_id,
            relation_type=relation_type,
            target_id=source_id,
            new_type=CYCLE_FALLBACK_RELATION,
        )
        relation_type = CYCLE_FALLBACK_RELATION
    await neo4j_storage.merge_relation(
        driver,
        source_id=source_id,
        relation_type=relation_type,
        target_id=target_id,
        confidence=confidence,
        sources=sources,
        source_confidences=source_confidences,
        extracted_by=extracted_by,
    )
    return relation_type


def _merge_sources(existing: list[str] | None, doc_id: str) -> list[str]:
    return sorted({*(existing or []), doc_id})


def _merge_source_confidences(
    existing_sources: list[str] | None,
    existing_source_confidences: list[float] | None,
    fallback_confidence: float,
    doc_id: str,
    confidence: float,
) -> list[float]:
    """Array paralelo a `_merge_sources` (doc 04 §5, decidido 2026-08-13): la
    confidence "cruda" con la que se agregó cada fuente, para poder recalcular
    al perder una. Si una fuente previa no tiene su propia entrada (datos de
    antes de este sprint), usa `fallback_confidence` (la confidence agregada del
    nodo) como mejor aproximación disponible."""
    pairs = {
        source: (
            existing_source_confidences[i]
            if existing_source_confidences is not None and i < len(existing_source_confidences)
            else fallback_confidence
        )
        for i, source in enumerate(existing_sources or [])
    }
    pairs[doc_id] = confidence
    return [pairs[source] for source in sorted(pairs)]


def _merge_aliases(existing: list[str] | None, entity: EntityCandidate) -> list[str]:
    return sorted({*(existing or []), *entity.aliases, entity.name})


def _boosted_confidence(existing: float | None, entity: EntityCandidate) -> float:
    """Doc 02 §4 regla 4: cada nueva mención sube la confianza del nodo."""
    return min(1.0, max(existing or 0.0, entity.confidence) + ALIAS_BOOST)


async def _merge_with_candidate(
    driver: Any,
    candidate: dict[str, Any],
    entity: EntityCandidate,
    *,
    doc_id: str,
    extracted_by: str = LLM_EXTRACTED_BY,
) -> str:
    return await neo4j_storage.merge_node(
        driver,
        node_type=entity.type,
        canonical_name=candidate["canonical_name"],
        name=candidate.get("name") or entity.name,
        aliases=_merge_aliases(candidate.get("aliases"), entity),
        confidence=_boosted_confidence(candidate.get("confidence"), entity),
        sources=_merge_sources(candidate.get("sources"), doc_id),
        source_confidences=_merge_source_confidences(
            candidate.get("sources"),
            candidate.get("source_confidences"),
            candidate.get("confidence") or 0.0,
            doc_id,
            entity.confidence,
        ),
        extracted_by=extracted_by,
    )


async def _resolve_entity(
    driver: Any,
    entity: EntityCandidate,
    *,
    doc_id: str,
    engine: AsyncEngine,
    embed: AsyncEmbed,
    merge_verdict: MergeVerdict,
    extracted_by: str = LLM_EXTRACTED_BY,
) -> str:
    """Entity resolution (doc 05 §4, doc 12 §3). Paso 2 (match exacto) sigue
    igual; paso 3 (similitud) ahora es una búsqueda ANN indexada contra
    `node_embeddings` (doc 12 §3) en vez de traer todos los nodos del tipo y
    calcular coseno en memoria — el veredicto sigue siendo del LLM, no del
    score de similitud solo."""
    canonical = canonicalize(entity.name)
    [vector] = await embed([entity.name])

    # Paso 2: match exacto por canonical_name + tipo (barato, un solo nodo).
    # doc 16 §3.2b: singular/plural del mismo tipo cuenta como match exacto.
    exact = await neo4j_storage.fetch_node_by_canonical_name(driver, entity.type, canonical)
    for variant in [] if exact is not None else plural_variants(canonical):
        exact = await neo4j_storage.fetch_node_by_canonical_name(driver, entity.type, variant)
        if exact is not None:
            break
    if exact is not None:
        node_id = await _merge_with_candidate(
            driver, exact, entity, doc_id=doc_id, extracted_by=extracted_by
        )
    else:
        # Paso 3: candidatos por ANN (banda amplia) → veredicto del LLM decide.
        # `node_embeddings` solo indexa canonical_name/embedding — el nodo
        # completo (aliases/confidence/sources) se vuelve a pedir a Neo4j,
        # que sigue siendo la fuente de verdad (ADR-0003).
        candidates = await similar_nodes(
            engine, vector, node_type=entity.type, floor=SIMILARITY_CANDIDATE_FLOOR
        )
        matched = None
        for candidate in candidates:
            if differs_only_in_digits(canonical, candidate["canonical_name"]):
                continue  # doc 16 §3.2b: versiones distintas, no se fusionan
            full = await neo4j_storage.fetch_node_by_canonical_name(
                driver, entity.type, candidate["canonical_name"]
            )
            if full is None:
                continue  # índice desincronizado (nodo borrado tras el último embed)
            candidate_name = full.get("name") or full["canonical_name"]
            if await merge_verdict(entity.name, candidate_name):
                matched = full
                break

        if matched is not None:
            node_id = await _merge_with_candidate(
                driver, matched, entity, doc_id=doc_id, extracted_by=extracted_by
            )
        else:
            # Paso 4: sin match — nodo nuevo con la evidencia de este documento.
            node_id = await neo4j_storage.merge_node(
                driver,
                node_type=entity.type,
                canonical_name=canonical,
                name=entity.name,
                aliases=list(dict.fromkeys(entity.aliases)),
                confidence=entity.confidence,
                sources=[doc_id],
                source_confidences=[entity.confidence],
                extracted_by=extracted_by,
            )

    await upsert_node_embedding(
        engine,
        node_id=node_id,
        canonical_name=canonical,
        node_type=entity.type,
        embedding=vector,
    )
    return node_id


async def _sync_relations(
    driver: Any,
    relations: list[RelationCandidate],
    node_ids: dict[str, str],
    doc_id: str,
    *,
    extracted_by: str = LLM_EXTRACTED_BY,
) -> int:
    written = 0
    for relation in relations:
        source_id = node_ids.get(canonicalize(relation.source))
        target_id = node_ids.get(canonicalize(relation.target))
        if source_id is None or target_id is None:
            continue  # defensivo: s8 ya restringe a entidades conocidas
        await merge_llm_relation(
            driver,
            source_id=source_id,
            relation_type=relation.relation,
            target_id=target_id,
            confidence=relation.confidence,
            sources=[doc_id],
            source_confidences=[relation.confidence],
            extracted_by=extracted_by,
        )
        written += 1
    return written


def _note_key(source_id: str) -> str:
    """Clave de dedupe del nodo `Document` de una nota (doc 12 §10.4.1): el
    `source_id` sin extensión, canonicalizado — así el nodo del documento en
    curso y el que resuelve un `[[wikilink]]` a ese mismo archivo caen en la
    misma clave."""
    stem = source_id[:-3] if source_id.endswith(".md") else source_id
    return canonicalize(stem)


async def _merge_document_node(driver: Any, *, source_id: str, title: str, doc_id: str) -> str:
    """Nodo `Document` por nota (doc 12 §10.4.1), keyed por `source_id`."""
    return await neo4j_storage.merge_node(
        driver,
        node_type="Document",
        canonical_name=_note_key(source_id),
        name=title or source_id,
        aliases=[],
        confidence=1.0,
        sources=[doc_id],
        extracted_by="obsidian.note",
    )


async def _sync_structural_edges(
    driver: Any,
    engine: AsyncEngine,
    *,
    doc_id: str,
    document: dict[str, Any],
    entity_node_ids: list[str],
    note_kind: str = APUNTE,
) -> dict[str, int]:
    """Aristas determinísticas desde la estructura del vault (doc 12 §10.4):
    nodo `Document` por nota + wikilinks + nota↔entidad + tags compartidos +
    frontmatter tipado. Sin LLM."""
    connector = document["connector"]
    source_id = document["source_id"]
    title = document.get("title") or source_id
    links = [str(x) for x in (document.get("links") or [])]
    keywords = [str(x) for x in (document.get("keywords") or [])]
    frontmatter = (document.get("source_metadata") or {}).get("frontmatter") or {}

    doc_node_id = await _merge_document_node(
        driver, source_id=source_id, title=title, doc_id=doc_id
    )
    await neo4j_storage.set_note_kind(driver, node_id=doc_node_id, note_kind=note_kind)
    counts = {"wikilink": 0, "note_entity": 0, "shared_tag": 0, "frontmatter": 0}

    # §10.4.3: cada entidad resuelta queda colgada de su nota — lo que saca de
    # aislamiento a las entidades que no tienen relación tipada con otra.
    for entity_id in dict.fromkeys(entity_node_ids):
        await neo4j_storage.merge_relation(
            driver,
            source_id=doc_node_id,
            relation_type="MENTIONS",
            target_id=entity_id,
            confidence=NOTE_ENTITY_CONFIDENCE,
            sources=[doc_id],
            extracted_by=BY_NOTE_ENTITY,
        )
        counts["note_entity"] += 1

    # §10.4.2: [[wikilinks]] → arista Document→Document (conexión escrita a mano).
    resolved = await resolve_note_targets(engine, connector=connector, targets=links)
    for row in resolved.values():
        if str(row["doc_id"]) == doc_id:
            continue
        target_node_id = await _merge_document_node(
            driver,
            source_id=row["source_id"],
            title=row.get("title") or row["source_id"],
            doc_id=str(row["doc_id"]),
        )
        await neo4j_storage.merge_relation(
            driver,
            source_id=doc_node_id,
            relation_type="MENTIONS",
            target_id=target_node_id,
            confidence=WIKILINK_CONFIDENCE,
            sources=[doc_id],
            extracted_by=BY_WIKILINK,
        )
        counts["wikilink"] += 1

    # §10.4.4: notas que comparten un tag → RELATED_TO débil, con tope de fan-out.
    siblings = await docs_sharing_keywords(
        engine,
        connector=connector,
        doc_id=uuid.UUID(doc_id),
        keywords=keywords,
        limit=MAX_SHARED_TAG_SIBLINGS,
    )
    for row in siblings:
        target_node_id = await _merge_document_node(
            driver,
            source_id=row["source_id"],
            title=row.get("title") or row["source_id"],
            doc_id=str(row["doc_id"]),
        )
        await neo4j_storage.merge_relation(
            driver,
            source_id=doc_node_id,
            relation_type="RELATED_TO",
            target_id=target_node_id,
            confidence=SHARED_TAG_CONFIDENCE,
            sources=[doc_id],
            extracted_by=BY_SHARED_TAG,
        )
        counts["shared_tag"] += 1

    # §10.4.5: frontmatter con semántica clara → arista tipada.
    for spec in frontmatter_edges(frontmatter, document.get("author")):
        target_node_id = await neo4j_storage.merge_node(
            driver,
            node_type=spec.target_node_type,
            canonical_name=canonicalize(spec.target_name),
            name=spec.target_name,
            aliases=[],
            confidence=spec.confidence,
            sources=[doc_id],
            extracted_by=spec.extracted_by,
        )
        await neo4j_storage.merge_relation(
            driver,
            source_id=doc_node_id,
            relation_type=spec.relation_type,
            target_id=target_node_id,
            confidence=spec.confidence,
            sources=[doc_id],
            extracted_by=spec.extracted_by,
        )
        counts["frontmatter"] += 1

    return counts


async def sync_cooccurrence_relations(
    driver: Any,
    engine: AsyncEngine,
    *,
    touching_node_ids: list[str] | None,
    min_chunks: int = COOCCURRENCE_MIN_CHUNKS,
    min_docs: int = COOCCURRENCE_MIN_DOCS,
    limit: int = COOCCURRENCE_MAX_PAIRS,
) -> int:
    """Aristas `RELATED_TO` por co-ocurrencia de entidades en el mismo chunk
    (doc 12 §10.5). `touching_node_ids` acota a los pares tocados por un
    `graph_sync` reciente; `None` es la pasada completa del backfill."""
    pairs = await cooccurring_node_pairs(
        engine,
        min_chunks=min_chunks,
        min_docs=min_docs,
        limit=limit,
        touching_node_ids=touching_node_ids,
    )
    written = 0
    for pair in pairs:
        n_chunks = int(pair["n_chunks"])
        confidence = min(0.85, 0.4 + 0.05 * (n_chunks - min_chunks))
        await neo4j_storage.merge_relation(
            driver,
            source_id=pair["node_a"],
            relation_type="RELATED_TO",
            target_id=pair["node_b"],
            confidence=round(confidence, 3),
            sources=[],
            extracted_by="cooccurrence",
        )
        written += 1
    return written


def _merge_entities_by_canonical_name(entities: list[EntityCandidate]) -> list[EntityCandidate]:
    """La misma entidad puede aparecer en varios chunks del mismo documento
    (doc 12 §5) — se mergea antes de pasar por `_resolve_entity` para no
    embedear/consultar Neo4j una vez por mención repetida. `name` queda con
    la primera mención vista; `aliases`/`chunk_ids` se unen; `confidence` es
    el máximo entre menciones."""
    merged: dict[tuple[str, str], EntityCandidate] = {}
    for entity in entities:
        key = (canonicalize(entity.name), entity.type)
        existing = merged.get(key)
        if existing is None:
            merged[key] = entity
            continue
        merged[key] = existing.model_copy(
            update={
                "aliases": list(dict.fromkeys([*existing.aliases, *entity.aliases])),
                "confidence": max(existing.confidence, entity.confidence),
                "chunk_ids": list(dict.fromkeys([*existing.chunk_ids, *entity.chunk_ids])),
            }
        )
    return list(merged.values())


def _merge_relations_by_triple(relations: list[RelationCandidate]) -> list[RelationCandidate]:
    """Mismo criterio que `_merge_entities_by_canonical_name`, para relaciones
    propuestas por más de un chunk (fuente/relación/destino canonicalizados)."""
    merged: dict[tuple[str, str, str], RelationCandidate] = {}
    for relation in relations:
        key = (canonicalize(relation.source), relation.relation, canonicalize(relation.target))
        existing = merged.get(key)
        if existing is None:
            merged[key] = relation
            continue
        merged[key] = existing.model_copy(
            update={
                "confidence": max(existing.confidence, relation.confidence),
                "chunk_ids": list(dict.fromkeys([*existing.chunk_ids, *relation.chunk_ids])),
            }
        )
    return list(merged.values())


def _count_mentioned(text: str, entity_names: list[str]) -> int:
    """Pre-filtro barato antes de pedirle relaciones al LLM (doc 12 §7): sin
    NLP, solo substring case-insensitive — evita gastar una llamada en un
    chunk que claramente no menciona a nadie conocido."""
    lowered = text.lower()
    return sum(1 for name in entity_names if name.lower() in lowered)


async def _extract_entities_and_relations(
    chunks: list[tuple[uuid.UUID, str]],
    *,
    generate_entities: AsyncGenerate,
    generate_relations: AsyncGenerate,
    note_kind: str = APUNTE,
    excluded_names: frozenset[str] = frozenset(),
    issues: list[str] | None = None,
) -> tuple[list[EntityCandidate], list[RelationCandidate]]:
    """s7 → s8 por chunk (doc 12 §5), llamando al LLM directamente (mismo
    estilo que `tasks/enrich.py`) — reemplaza la versión anterior que corría
    una sola vez sobre el documento completo truncado a 8000 caracteres.

    doc 16 §3.2: el tipo de nota decide qué se extrae (`extraction_policy`) y los
    prompts reciben el texto normalizado (`normalize_for_extraction`); la
    evidencia sigue apuntando a los chunks originales.

    `excluded_names` (canonicalizados, ver `_linked_index_names`) descarta las
    entidades que solo son el nombre de un índice enlazado desde la nota."""
    policy = extraction_policy(note_kind)
    if not policy.run_llm:
        return [], []
    chunks = [
        (chunk_id, normalize_for_extraction(chunk_text, kind=note_kind))
        for chunk_id, chunk_text in chunks
    ]
    all_entities: list[EntityCandidate] = []
    for chunk_id, chunk_text in chunks:
        entities_prompt = build_entities_prompt(chunk_text)
        if entities_prompt is None:
            continue
        raw = await generate_entities(entities_prompt)
        parsed = parse_entities(raw)
        problem = extraction_problem(raw, valid_items=len(parsed))
        if problem and issues is not None:
            issues.append(f"entidades:{problem}")
        for entity in parsed:
            if not allows_entity(policy, entity.type):
                continue
            if canonicalize(entity.name) in excluded_names:
                continue
            all_entities.append(entity.model_copy(update={"chunk_ids": [chunk_id]}))
    entities = _merge_entities_by_canonical_name(all_entities)

    entity_names = [entity.name for entity in entities]
    all_relations: list[RelationCandidate] = []
    for chunk_id, chunk_text in chunks:
        if _count_mentioned(chunk_text, entity_names) < 2:
            continue
        relations_prompt = build_relations_prompt(chunk_text, entity_names)
        if relations_prompt is None:
            continue
        raw = await generate_relations(relations_prompt)
        parsed_relations = parse_relations(raw, entity_names)
        problem = extraction_problem(raw, valid_items=len(parsed_relations))
        if problem and issues is not None:
            issues.append(f"relaciones:{problem}")
        for relation in parsed_relations:
            if not allows_relation(policy, relation.relation):
                continue
            all_relations.append(relation.model_copy(update={"chunk_ids": [chunk_id]}))
    relations = _merge_relations_by_triple(all_relations)

    return entities, relations


def _classify_document(
    document: dict[str, Any] | None, title: str, chunks: list[tuple[uuid.UUID, str]]
) -> str:
    """Tipo de nota (doc 16 §3.2a) a partir de lo que ya está en Postgres."""
    if document is None:
        return APUNTE
    metadata = document.get("source_metadata") or {}
    declared = metadata.get("declared_kind")
    return classify_note(
        title=title,
        source_id=str(document.get("source_id") or ""),
        text="\n".join(chunk_text for _, chunk_text in chunks),
        link_count=len(document.get("links") or []),
        declared_kind=str(declared) if declared else None,
    )


async def _linked_index_names(engine: AsyncEngine, document: dict[str, Any]) -> frozenset[str]:
    """Nombres canonicalizados de las notas índice (MOC) que esta nota enlaza.

    doc 16 §3.9: el LLM extrae `Universidad MOC` como entidad en las notas que lo
    enlazan, y esa conexión ya la da la arista estructural del wikilink. Solo se
    filtran los destinos de tipo `indice`: en el vault real, 465 de las 706
    entidades que coinciden con un wikilink de su nota son conceptos con nota
    propia (`django`, `docker`) y esas se conservan. El tipo del destino sale del
    mismo clasificador determinista, sin LLM."""
    links = [str(x) for x in (document.get("links") or [])]
    if not links:
        return frozenset()
    resolved = await resolve_note_targets(engine, connector=document["connector"], targets=links)
    names: set[str] = set()
    for target, row in resolved.items():
        target_doc_id = uuid.UUID(str(row["doc_id"]))
        loaded = await _load_document_chunks(engine, target_doc_id)
        if loaded is None:
            continue
        title, chunks = loaded
        target_document = await get_document(engine, target_doc_id)
        if _classify_document(target_document, title, chunks) != INDICE:
            continue
        names.add(canonicalize(target.rsplit("/", 1)[-1]))
        if title:
            names.add(canonicalize(title))
    return frozenset(names)


async def _sync_graph(
    doc_id: uuid.UUID,
    *,
    engine: AsyncEngine,
    driver: Any,
    generate_entities: AsyncGenerate,
    generate_relations: AsyncGenerate,
    embed: AsyncEmbed,
    merge_verdict: MergeVerdict,
    extracted_by: str = LLM_EXTRACTED_BY,
) -> dict[str, Any]:
    """Núcleo testeable con fakes (engine/driver/LLM inyectados)."""
    loaded = await _load_document_chunks(engine, doc_id)
    if loaded is None:
        return {"doc_id": str(doc_id), "synced": False}
    _title, chunks = loaded
    document = await get_document(engine, doc_id)
    note_kind = _classify_document(document, _title, chunks)
    excluded_names = (
        await _linked_index_names(engine, document)
        if document is not None and extraction_policy(note_kind).run_llm
        else frozenset()
    )

    issues: list[str] = []
    entities, relations = await _extract_entities_and_relations(
        chunks,
        issues=issues,
        generate_entities=generate_entities,
        generate_relations=generate_relations,
        note_kind=note_kind,
        excluded_names=excluded_names,
    )
    # Una nota larga sin ninguna entidad es sospechosa aunque el JSON fuera válido.
    if (
        not entities
        and extraction_policy(note_kind).run_llm
        and sum(len(text) for _, text in chunks) >= LONG_NOTE_CHARS
    ):
        issues.append("nota_larga_sin_entidades")
    if issues:
        logger.warning("extraccion_incompleta doc_id=%s problemas=%s", doc_id, issues)

    # s9: boost por alias ya aplicado en _resolve_entity/_boosted_confidence al
    # fusionar con lo existente; aquí solo se normalizan las candidatas nuevas.
    normalized = apply_confidence_rules(
        ParsedDocument(doc_id=doc_id, title=_title, entities=entities)
    ).entities

    node_ids: dict[str, str] = {}
    for entity in normalized:
        node_ids[canonicalize(entity.name)] = await _resolve_entity(
            driver,
            entity,
            doc_id=str(doc_id),
            engine=engine,
            embed=embed,
            merge_verdict=merge_verdict,
            extracted_by=extracted_by,
        )

    relations_written = await _sync_relations(
        driver, relations, node_ids, str(doc_id), extracted_by=extracted_by
    )

    # doc 12 §10.4: aristas determinísticas desde la estructura del vault — la
    # fuente primaria de conectividad; la extracción LLM (arriba) es refuerzo.
    structural: dict[str, int] = {}
    if document is not None:
        structural = await _sync_structural_edges(
            driver,
            engine,
            doc_id=str(doc_id),
            document=document,
            entity_node_ids=list(node_ids.values()),
            note_kind=note_kind,
        )

    if document is not None:
        await neo4j_storage.set_extraction_issues(driver, doc_id=str(doc_id), issues=issues)

    # doc 12 §4: persiste qué nodos salieron de cada chunk — EntityCandidate.chunk_ids
    # es transitorio, esto es lo único que sobrevive para que la task de relaciones
    # cross-documento sepa, más tarde, a qué entidades corresponde este chunk.
    chunk_to_nodes: dict[uuid.UUID, list[str]] = {}
    for entity in normalized:
        node_id = node_ids[canonicalize(entity.name)]
        for chunk_id in entity.chunk_ids:
            chunk_to_nodes.setdefault(chunk_id, []).append(node_id)
    for chunk_id, node_id_list in chunk_to_nodes.items():
        await set_chunk_entity_node_ids(engine, chunk_id, list(dict.fromkeys(node_id_list)))

    return {
        "doc_id": str(doc_id),
        "synced": True,
        "note_kind": note_kind,
        "extraction_issues": issues,
        "entities": len(normalized),
        "relations": relations_written,
        "structural": structural,
        "node_ids": list(node_ids.values()),
        "chunk_ids": [str(chunk_id) for chunk_id, _ in chunks],
    }


async def _async_graph_sync(doc_id: uuid.UUID) -> dict[str, Any]:
    settings = get_settings()
    llm = OllamaLLMClient(settings)
    embedder = make_embedding_client(settings)
    engine = create_engine(settings)
    driver = neo4j_storage.create_driver(settings)

    async def generate_entities(prompt: str) -> str:
        return await llm.generate(prompt, system=ENTITIES_SYSTEM, max_tokens=EXTRACTION_MAX_TOKENS)

    async def generate_relations(prompt: str) -> str:
        return await llm.generate(prompt, system=RELATIONS_SYSTEM, max_tokens=EXTRACTION_MAX_TOKENS)

    async def embed(texts: list[str]) -> list[list[float]]:
        return await embedder.embed(texts)

    async def merge_verdict(name_a: str, name_b: str) -> bool:
        return await _default_merge_verdict(generate_entities, name_a, name_b)

    try:
        return await _sync_graph(
            doc_id,
            engine=engine,
            driver=driver,
            generate_entities=generate_entities,
            generate_relations=generate_relations,
            embed=embed,
            merge_verdict=merge_verdict,
            extracted_by=llm_extracted_by(settings.ollama_llm_model),
        )
    finally:
        await llm.aclose()
        await embedder.aclose()
        await driver.close()
        await engine.dispose()


# Con varias notas a la vez, Ollama las encola y el timeout corre mientras esperan.
# Sin reintento la nota quedaba fuera del grafo hasta que alguien la editara.
# La tarea es idempotente (MERGE), así que repetirla es seguro.
@app.task(
    name="kos.graph_sync",
    autoretry_for=(httpx.TransportError,),
    retry_backoff=60,
    max_retries=4,
)
def graph_sync(doc_id: str) -> dict[str, Any]:
    """Extrae entidades/relaciones y las sincroniza a Neo4j (idempotente por MERGE).

    Encadena `kos.recommend_from_graph_update` (Sprint 22, doc 11 §3) cuando
    sincronizó algo real: hasta este sprint, `GraphUpdated` solo se emitía
    desde correcciones manuales de grafo — el camino automático (esta task)
    nunca lo disparaba pese a que su propio docstring lo prometía
    (`kos_core.schemas.events.GraphUpdated`)."""
    result = asyncio.run(_async_graph_sync(uuid.UUID(doc_id)))
    if result.get("synced") and result.get("node_ids"):
        # Import diferido: evita un ciclo de import a nivel de módulo entre
        # graph_sync.py y recommend.py (ambos se registran en celery_app.py).
        from kos_workers.tasks.recommend import recommend_from_graph_update

        recommend_from_graph_update.delay(node_ids=result["node_ids"], relation_ids=[])
    if result.get("synced") and result.get("chunk_ids"):
        # doc 12 §4: mismo motivo de import diferido que arriba.
        from kos_workers.tasks.cross_doc_relations import discover_cross_document_relations

        discover_cross_document_relations.delay(
            doc_id=result["doc_id"], chunk_ids=result["chunk_ids"]
        )
    if result.get("synced") and result.get("node_ids"):
        # doc 12 §10.5: pasada incremental de co-ocurrencia sobre los pares que
        # tocan los nodos de este documento.
        from kos_workers.tasks.cooccurrence_relations import discover_cooccurrence_relations

        discover_cooccurrence_relations.delay(node_ids=result["node_ids"])
    return result
