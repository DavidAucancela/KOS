"""Cliente de PostgreSQL + pgvector y esquema de tablas de documentos/chunks.

El esquema se versiona con Alembic (`kos_core/alembic/`), único dueño del
esquema (doc 10 §9); estas Table son la referencia para leer/escribir.
"""

from __future__ import annotations

import uuid as uuid_lib
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    MetaData,
    Table,
    Text,
    UniqueConstraint,
    func,
    select,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)
from sqlalchemy.pool import NullPool

from kos_core.confidence import ALIAS_BOOST
from kos_core.config import Settings
from kos_core.schemas.conversation import Conversation, Message
from kos_core.schemas.documents import ParsedDocument
from kos_core.schemas.plan import Plan
from kos_core.schemas.plan_metrics import (
    AgentDistribution,
    AgentLatency,
    DegradationBreakdown,
    LatencyBucket,
    PeriodSummary,
    compute_insights,
)

EMBEDDING_DIM = 1024  # dimensión de bge-m3

metadata = MetaData()

sources_table = Table(
    "sources",
    metadata,
    Column("source_uuid", UUID(as_uuid=True), primary_key=True),
    Column("name", Text, nullable=False, unique=True),
    Column("connector", Text, nullable=False),
    Column("config", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("enabled", Boolean, nullable=False, server_default=text("true")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

documents_table = Table(
    "documents",
    metadata,
    Column("doc_id", UUID(as_uuid=True), primary_key=True),
    Column(
        "source_uuid",
        UUID(as_uuid=True),
        ForeignKey("sources.source_uuid", ondelete="SET NULL"),
        index=True,
    ),
    Column("connector", Text, nullable=False),
    Column("source_id", Text, nullable=False),
    Column("title", Text),
    Column("summary", Text),
    Column("author", Text),
    Column("language", Text),
    Column("doc_type", Text, nullable=False, server_default=text("'content'"), index=True),
    Column("keywords", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("links", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("confidence", Float, nullable=False, server_default=text("1.0")),
    Column("content_hash", Text),
    Column("source_metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("created_at", DateTime(timezone=True)),
    Column("modified_at", DateTime(timezone=True)),
    Column("fetched_at", DateTime(timezone=True), nullable=False),
    Column("deleted_at", DateTime(timezone=True)),
    UniqueConstraint("connector", "source_id", name="uq_documents_connector_source"),
)

chunks_table = Table(
    "chunks",
    metadata,
    Column("chunk_id", UUID(as_uuid=True), primary_key=True),
    Column(
        "doc_id",
        UUID(as_uuid=True),
        ForeignKey("documents.doc_id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    ),
    Column("text", Text, nullable=False),
    Column("position", Integer, nullable=False),
    Column("start_offset", Integer),
    Column("end_offset", Integer),
    Column("embedding", Vector(EMBEDDING_DIM)),
    Column("metadata", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("entity_node_ids", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
)

memory_items_table = Table(
    "memory_items",
    metadata,
    Column("memory_id", UUID(as_uuid=True), primary_key=True),
    Column("type", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("embedding", Vector(EMBEDDING_DIM)),
    Column("entities", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("sources", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("confidence", Float, nullable=False, server_default=text("1.0")),
    Column("salience", Float, nullable=False, server_default=text("0.5")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("last_accessed_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
    Column("archived_at", DateTime(timezone=True)),
    Column(
        "superseded_by",
        UUID(as_uuid=True),
        ForeignKey("memory_items.memory_id", ondelete="SET NULL"),
    ),
    Column("locked", Boolean, nullable=False, server_default=text("false")),
)

recommendations_table = Table(
    "recommendations",
    metadata,
    Column("recommendation_id", UUID(as_uuid=True), primary_key=True),
    Column("type", Text, nullable=False, index=True),
    Column("title", Text, nullable=False),
    Column("description", Text, nullable=False, server_default=text("''")),
    Column("evidence", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("target_entities", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("confidence", Float, nullable=False, server_default=text("0.0")),
    Column("priority", Integer, nullable=False, server_default=text("0")),
    Column("status", Text, nullable=False, server_default=text("'pending'"), index=True),
    Column("dismissed_reason", Text),
    Column("source_event_id", Text),
    Column(
        "created_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    ),
    Column("resolved_at", DateTime(timezone=True)),
)

node_embeddings_table = Table(
    "node_embeddings",
    metadata,
    Column("node_id", Text, primary_key=True),
    Column("canonical_name", Text, nullable=False),
    Column("node_type", Text, nullable=False, index=True),
    Column("embedding", Vector(EMBEDDING_DIM), nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

memory_proposals_table = Table(
    "memory_proposals",
    metadata,
    Column("proposal_id", UUID(as_uuid=True), primary_key=True),
    Column("query", Text, nullable=False),
    Column("answer", Text, nullable=False),
    Column("sources", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("confidence", Float, nullable=False, server_default=text("0.0")),
    Column("status", Text, nullable=False, server_default=text("'pending'"), index=True),
    Column("rejected_reason", Text),
    Column("memory_id", UUID(as_uuid=True)),
    Column("trace_id", Text, nullable=False),
    Column(
        "created_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    ),
    Column("resolved_at", DateTime(timezone=True)),
)

plans_table = Table(
    "plans",
    metadata,
    Column("plan_id", UUID(as_uuid=True), primary_key=True),
    Column("query", Text, nullable=False),
    Column("steps", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("post", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("degraded", Boolean, nullable=False, server_default=text("false")),
    Column("degraded_reason", Text),
    Column("elapsed_ms", Float, nullable=False, server_default=text("0")),
    Column("trace_id", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)

conversations_table = Table(
    "conversations",
    metadata,
    Column("conversation_id", UUID(as_uuid=True), primary_key=True),
    Column("title", Text),
    Column(
        "created_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
    ),
    Column(
        "updated_at",
        DateTime(timezone=True),
        nullable=False,
        server_default=func.now(),
        index=True,
    ),
    Column("archived_at", DateTime(timezone=True)),
)

messages_table = Table(
    "messages",
    metadata,
    Column("message_id", UUID(as_uuid=True), primary_key=True),
    Column(
        "conversation_id",
        UUID(as_uuid=True),
        ForeignKey("conversations.conversation_id", ondelete="CASCADE"),
        nullable=False,
    ),
    Column("role", Text, nullable=False),
    Column("content", Text, nullable=False),
    Column("plan_id", UUID(as_uuid=True)),
    Column("evidence", JSONB, nullable=False, server_default=text("'[]'::jsonb")),
    Column("confidence", Float),
    Column("degraded", Boolean, nullable=False, server_default=text("false")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=func.now()),
)


# `cron_runs.job` de las pasadas del Recomendador: lo escribe el worker
# (`kos_workers.tasks.recommend`) y lo lee `business_metrics_snapshot`.
RECOMMENDER_JOB = "recommender"

cron_runs_table = Table(
    "cron_runs",
    metadata,
    Column("run_id", UUID(as_uuid=True), primary_key=True),
    Column("job", Text, nullable=False, server_default=text("'drain'")),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("finished_at", DateTime(timezone=True)),
    Column("status", Text, nullable=False, server_default=text("'running'")),
    Column("tasks_drained", Integer, nullable=False, server_default=text("0")),
    Column("detail", Text),
)
"""Ejecuciones del drain programado (ADR-0009). Sin esto, que el cron deje de
correr es invisible: el worker no es un proceso vivo al que mirarle el pulso.

`job` distingue quién corrió: `drain`, `memory_consolidate` y `RECOMMENDER_JOB`
(cada pasada real del Recomendador, con sus conteos en `detail`)."""


pending_vault_writes_table = Table(
    "pending_vault_writes",
    metadata,
    Column("write_id", UUID(as_uuid=True), primary_key=True),
    Column("op", Text, nullable=False),
    Column("source_name", Text, nullable=False),
    Column("payload", JSONB, nullable=False, server_default=text("'{}'::jsonb")),
    Column("requested_at", DateTime(timezone=True), nullable=False),
    Column("status", Text, nullable=False, server_default=text("'pending'")),
    Column("applied_at", DateTime(timezone=True)),
    Column("result_path", Text),
    Column("error", Text),
)
"""Escrituras al vault pendientes de materializar (doc 14 §5): la API no tiene
el filesystem del vault, el drain sí."""


def create_engine(settings: Settings) -> AsyncEngine:
    """Engine compartido. En `kos_serverless_mode` (doc 14 §2.2) se usa NullPool:
    un pool con conexiones ociosas abiertas emite keepalives, y eso impide que
    Railway duerma el servicio — que es de donde sale el ahorro del despliegue.
    Se paga una conexión nueva por request contra el pooler del proveedor."""
    if settings.kos_serverless_mode:
        return create_async_engine(settings.postgres_dsn, poolclass=NullPool)
    return create_async_engine(settings.postgres_dsn, pool_pre_ping=True)


def create_session_factory(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def start_cron_run(engine: AsyncEngine, *, job: str = "drain") -> uuid_lib.UUID:
    """Marca el inicio de una ejecución del cron y devuelve su id (ADR-0009)."""
    run_id = uuid_lib.uuid4()
    async with engine.begin() as conn:
        await conn.execute(
            cron_runs_table.insert().values(
                run_id=run_id, job=job, started_at=datetime.now(UTC), status="running"
            )
        )
    return run_id


async def finish_cron_run(
    engine: AsyncEngine,
    run_id: uuid_lib.UUID,
    *,
    status: str,
    tasks_drained: int = 0,
    detail: str | None = None,
) -> None:
    """Cierra la ejecución. `status`: `ok`, `truncated` (venció el timeout de
    30 min, doc 14 §4) o `error`."""
    async with engine.begin() as conn:
        await conn.execute(
            cron_runs_table.update()
            .where(cron_runs_table.c.run_id == run_id)
            .values(
                finished_at=datetime.now(UTC),
                status=status,
                tasks_drained=tasks_drained,
                detail=detail,
            )
        )


async def last_cron_run(engine: AsyncEngine, *, job: str = "drain") -> dict[str, Any] | None:
    """Última ejecución registrada, o None si el cron nunca corrió."""
    async with engine.connect() as conn:
        result = await conn.execute(
            select(cron_runs_table)
            .where(cron_runs_table.c.job == job)
            .order_by(cron_runs_table.c.started_at.desc())
            .limit(1)
        )
        row = result.mappings().first()
        return dict(row) if row else None


async def ping(engine: AsyncEngine) -> None:
    async with engine.connect() as conn:
        await conn.execute(text("SELECT 1"))


async def upsert_parsed_document(
    engine: AsyncEngine,
    parsed: ParsedDocument,
    *,
    connector: str,
    source_id: str,
    fetched_at: datetime,
    content_hash: str | None = None,
    source_uuid: uuid_lib.UUID | None = None,
) -> int:
    """Persiste un ParsedDocument de forma idempotente (doc 05 §6).

    Estrategia Sprint 2: delete + insert por doc_id (el diff de chunks para
    re-embeds parciales llega con la reingesta incremental, Sprint 5).
    Devuelve el número de chunks guardados. `body` no se persiste (el original
    vive en MinIO; el texto consultable, en los chunks).
    """
    # Los campos JSONB deben ser JSON-serializables: el frontmatter puede traer
    # date/datetime de YAML y el driver no los convierte solo.
    json_safe = parsed.model_dump(mode="json", include={"keywords", "links", "source_metadata"})
    async with engine.begin() as conn:
        await conn.execute(
            documents_table.delete().where(documents_table.c.doc_id == parsed.doc_id)
        )
        await conn.execute(
            documents_table.insert().values(
                doc_id=parsed.doc_id,
                source_uuid=source_uuid,
                connector=connector,
                source_id=source_id,
                title=parsed.title,
                summary=parsed.summary,
                author=parsed.author,
                language=parsed.language,
                doc_type=parsed.doc_type,
                keywords=json_safe["keywords"],
                links=json_safe["links"],
                confidence=parsed.confidence,
                content_hash=content_hash,
                source_metadata=json_safe["source_metadata"],
                created_at=parsed.created_at,
                modified_at=parsed.modified_at,
                fetched_at=fetched_at,
            )
        )
        if parsed.chunks:
            await conn.execute(
                chunks_table.insert(),
                [
                    {
                        "chunk_id": chunk.chunk_id,
                        "doc_id": chunk.doc_id,
                        "text": chunk.text,
                        "position": chunk.position.order,
                        "start_offset": chunk.position.start,
                        "end_offset": chunk.position.end,
                        "embedding": chunk.embedding,
                        "metadata": chunk.model_dump(mode="json")["metadata"],
                    }
                    for chunk in parsed.chunks
                ],
            )
    return len(parsed.chunks)


async def retire_documents(
    engine: AsyncEngine, *, source_uuid: uuid_lib.UUID, connector: str, source_ids: set[str]
) -> list[uuid_lib.UUID]:
    """Marca tombstone (doc 05 §5) y retira los chunks de documentos ausentes en la fuente.

    Filtrado por `source_uuid` además de `connector`: dos fuentes distintas pueden
    compartir conector (ej. dos vaults "obsidian"), y sin este filtro se
    retirarían por error documentos de una fuente ajena que comparte conector.
    El blob original sigue en MinIO (inmutable); solo se retira la evidencia
    consultable (chunks) y se registra `deleted_at`. Devuelve los `doc_id`
    retirados (antes solo la cantidad; Sprint 11 los necesita para propagar el
    tombstone al grafo, uno por uno, vía `kos.graph_retire_document`).
    """
    if not source_ids:
        return []
    async with engine.begin() as conn:
        rows = (
            (
                await conn.execute(
                    select(documents_table.c.doc_id).where(
                        documents_table.c.connector == connector,
                        documents_table.c.source_uuid == source_uuid,
                        documents_table.c.source_id.in_(source_ids),
                        documents_table.c.deleted_at.is_(None),
                    )
                )
            )
            .scalars()
            .all()
        )
        if not rows:
            return []
        await conn.execute(chunks_table.delete().where(chunks_table.c.doc_id.in_(rows)))
        await conn.execute(
            documents_table.update()
            .where(documents_table.c.doc_id.in_(rows))
            .values(deleted_at=func.now())
        )
        return list(rows)


# Columnas de auditoría de `GET /v1/documents/{id}` (doc 06 §2): sin `body` (no
# se persiste, vive en MinIO — el texto consultable está en los chunks).
_DOCUMENT_COLUMNS = [
    documents_table.c.doc_id,
    documents_table.c.source_uuid,
    documents_table.c.connector,
    documents_table.c.source_id,
    documents_table.c.title,
    documents_table.c.summary,
    documents_table.c.author,
    documents_table.c.language,
    documents_table.c.keywords,
    documents_table.c.links,
    documents_table.c.confidence,
    documents_table.c.content_hash,
    documents_table.c.created_at,
    documents_table.c.modified_at,
    documents_table.c.fetched_at,
    documents_table.c.deleted_at,
]


async def get_document(engine: AsyncEngine, doc_id: uuid_lib.UUID) -> dict[str, Any] | None:
    """Promovido a core en Sprint 16 (antes en `apps/api/.../document_service.py`)
    para que `GET /v1/documents/{id}` y la herramienta MCP `docs.read_document`
    compartan el mismo mapeo."""
    query = select(*_DOCUMENT_COLUMNS, documents_table.c.source_metadata).where(
        documents_table.c.doc_id == doc_id
    )
    async with engine.connect() as conn:
        row = (await conn.execute(query)).mappings().first()
        return dict(row) if row else None


async def list_chunks(
    engine: AsyncEngine, doc_id: uuid_lib.UUID, *, cursor: int | None, limit: int
) -> tuple[list[dict[str, Any]], int | None]:
    """Chunks de un documento en orden; el cursor es la última `position` vista.
    Promovido a core en Sprint 16 (antes en `apps/api/.../document_service.py`)
    para que `GET /v1/documents/{id}/chunks` y `docs.read_document` (MCP)
    compartan el mismo mapeo — el cuerpo de un documento se reconstruye
    concatenando chunks, no hay un `body` crudo persistido en Postgres."""
    query = (
        select(
            chunks_table.c.chunk_id,
            chunks_table.c.doc_id,
            chunks_table.c.text,
            chunks_table.c.position,
            chunks_table.c.start_offset,
            chunks_table.c.end_offset,
            chunks_table.c.metadata,
            chunks_table.c.embedding.is_not(None).label("has_embedding"),
        )
        .where(chunks_table.c.doc_id == doc_id)
        .order_by(chunks_table.c.position)
        .limit(limit)
    )
    if cursor is not None:
        query = query.where(chunks_table.c.position > cursor)
    async with engine.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    next_cursor = int(rows[-1]["position"]) if len(rows) == limit else None
    return rows, next_cursor


async def get_chunk(engine: AsyncEngine, chunk_id: uuid_lib.UUID) -> dict[str, Any] | None:
    """Un chunk individual con `embedding`/`entity_node_ids` (doc 12 §4): la
    task de relaciones cross-documento re-carga chunks por id en una corrida
    separada de la que los generó, no hay lista en memoria que reusar."""
    query = select(
        chunks_table.c.chunk_id,
        chunks_table.c.doc_id,
        chunks_table.c.text,
        chunks_table.c.embedding,
        chunks_table.c.entity_node_ids,
    ).where(chunks_table.c.chunk_id == chunk_id)
    async with engine.connect() as conn:
        row = (await conn.execute(query)).mappings().first()
        return dict(row) if row else None


async def set_chunk_entity_node_ids(
    engine: AsyncEngine, chunk_id: uuid_lib.UUID, node_ids: list[str]
) -> None:
    """Persiste qué nodos de Neo4j salieron de este chunk (doc 12 §4) — se
    llama al final de cada `graph_sync`, para que una corrida posterior de
    relaciones cross-documento sepa, dado el chunk_id de OTRO documento, a
    qué entidades ya resueltas corresponde."""
    async with engine.begin() as conn:
        await conn.execute(
            chunks_table.update()
            .where(chunks_table.c.chunk_id == chunk_id)
            .values(entity_node_ids=node_ids)
        )


async def insert_memory(
    engine: AsyncEngine,
    *,
    memory_id: uuid_lib.UUID,
    type: str,
    content: str,
    embedding: list[float] | None,
    entities: list[str],
    sources: list[dict[str, Any]],
    confidence: float,
    salience: float,
) -> None:
    """Escribe una `MemoryItem` (doc 04 §2); `kos.memory_learn`/`kos.memory_consolidate`
    son los únicos llamadores (v0.4 como pipeline fijo, doc 04 §1.1). `sources` es
    JSONB de pares `{doc_id, confidence}` (doc 04 §5, decidido 2026-08-13; antes
    lista plana de `doc_id`) — quien llama ya arma cada par, esto solo persiste."""
    async with engine.begin() as conn:
        await conn.execute(
            memory_items_table.insert().values(
                memory_id=memory_id,
                type=type,
                content=content,
                embedding=embedding,
                entities=entities,
                sources=sources,
                confidence=confidence,
                salience=salience,
            )
        )


# Columnas de auditoría (doc 06 §2 `GET /v1/memory`): sin `embedding` — 1024
# floats que ningún consumidor de la API necesita ver, solo pesan la respuesta.
_MEMORY_COLUMNS = [
    memory_items_table.c.memory_id,
    memory_items_table.c.type,
    memory_items_table.c.content,
    memory_items_table.c.entities,
    memory_items_table.c.sources,
    memory_items_table.c.confidence,
    memory_items_table.c.salience,
    memory_items_table.c.created_at,
    memory_items_table.c.last_accessed_at,
    memory_items_table.c.archived_at,
    memory_items_table.c.superseded_by,
    memory_items_table.c.locked,
]


async def get_memory(engine: AsyncEngine, memory_id: uuid_lib.UUID) -> dict[str, Any] | None:
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    select(*_MEMORY_COLUMNS).where(memory_items_table.c.memory_id == memory_id)
                )
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None


async def list_memories(
    engine: AsyncEngine,
    *,
    type: str | None = None,
    q: str | None = None,
    cursor: uuid_lib.UUID | None = None,
    limit: int = 20,
    include_archived: bool = False,
) -> tuple[list[dict[str, Any]], uuid_lib.UUID | None]:
    """Auditoría de memoria (doc 06 §2 `GET /v1/memory?type=&q=`).

    `q` es un filtro de texto simple (`ILIKE` sobre `content`), no búsqueda
    semántica — alcanzaba para auditar sin sumar una dependencia del embedder
    a un endpoint de solo lectura; búsqueda semántica sobre memoria queda para
    cuando `/v1/query` de verdad la consuma (deuda visible, doc 04 §3 paso 3).
    """
    query = select(*_MEMORY_COLUMNS).order_by(memory_items_table.c.memory_id).limit(limit)
    if not include_archived:
        query = query.where(memory_items_table.c.archived_at.is_(None))
    if type is not None:
        query = query.where(memory_items_table.c.type == type)
    if q is not None:
        query = query.where(memory_items_table.c.content.ilike(f"%{q}%"))
    if cursor is not None:
        query = query.where(memory_items_table.c.memory_id > cursor)
    async with engine.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    next_cursor = rows[-1]["memory_id"] if len(rows) == limit else None
    return rows, next_cursor


async def archive_memory(engine: AsyncEngine, memory_id: uuid_lib.UUID) -> bool:
    """'Olvidar' (doc 06 §2 `DELETE /v1/memory/{id}`): archivado, nunca borrado
    físico (doc 04 §3: 'nada se borra sin pasar por estado archivado')."""
    async with engine.begin() as conn:
        result = await conn.execute(
            memory_items_table.update()
            .where(
                memory_items_table.c.memory_id == memory_id,
                memory_items_table.c.archived_at.is_(None),
            )
            .values(archived_at=func.now())
        )
        return result.rowcount > 0


async def correct_memory(
    engine: AsyncEngine,
    memory_id: uuid_lib.UUID,
    *,
    content: str | None = None,
    type: str | None = None,
    confidence: float | None = None,
) -> dict[str, Any] | None:
    """Corrección manual de memoria (doc 04 §5, análogo a `correct_node` en el
    grafo): fija los campos provistos y marca la fila `locked=true`. Si no se
    pasa `confidence`, se asienta en 1.0 — una aserción del usuario vale como
    evidencia plena, mismo criterio que `correct_node` (`confidence=1.0`).

    `None` si la memoria no existe o ya está archivada. Devuelve la fila
    actualizada (columnas de auditoría)."""
    values: dict[str, Any] = {"locked": True}
    if content is not None:
        values["content"] = content
    if type is not None:
        values["type"] = type
    values["confidence"] = 1.0 if confidence is None else confidence
    async with engine.begin() as conn:
        result = await conn.execute(
            memory_items_table.update()
            .where(
                memory_items_table.c.memory_id == memory_id,
                memory_items_table.c.archived_at.is_(None),
            )
            .values(**values)
            .returning(*_MEMORY_COLUMNS)
        )
        row = result.mappings().first()
        return dict(row) if row else None


async def list_unconsolidated_episodic(engine: AsyncEngine) -> list[dict[str, Any]]:
    """Memorias episódicas activas con embedding, candidatas de `kos.memory_consolidate`
    (doc 04 §3 paso 2): ni archivadas ni ya fusionadas en una semántica anterior.

    Excluye las `locked`: una episódica que el usuario corrigió a mano no se
    pliega en silencio dentro de una semántica ni se marca `superseded_by`."""
    query = select(memory_items_table).where(
        memory_items_table.c.type == "episodic",
        memory_items_table.c.archived_at.is_(None),
        memory_items_table.c.superseded_by.is_(None),
        memory_items_table.c.embedding.is_not(None),
        memory_items_table.c.locked.is_(False),
    )
    async with engine.connect() as conn:
        return [dict(row) for row in (await conn.execute(query)).mappings().all()]


async def retire_memory_sources(engine: AsyncEngine, doc_id: str) -> dict[str, int]:
    """Contraparte de `retire_document` (Neo4j) para memoria (doc 04 §5, Sprint 14):
    saca `doc_id` de `sources[]` de las memorias activas que lo mencionan y
    recalcula `confidence` con lo que sobrevive — misma fórmula que el grafo,
    `min(1.0, max(confidence base restante) + ALIAS_BOOST x (n_restantes - 1))`.
    Sin ninguna fuente restante, se archiva en vez de recalcular (doc 04 §3:
    nada se borra sin pasar por archivado).

    Una memoria `locked` (corrección manual, análogo a `locked` en el grafo,
    doc 02 §4 regla 5): pierde la fuente igual, pero conserva su `confidence` y
    NO se archiva aunque quede sin ninguna — el valor lo fijó el usuario."""
    async with engine.begin() as conn:
        rows = (
            await conn.execute(
                select(
                    memory_items_table.c.memory_id,
                    memory_items_table.c.sources,
                    memory_items_table.c.locked,
                ).where(
                    memory_items_table.c.archived_at.is_(None),
                    memory_items_table.c.sources.contains([{"doc_id": doc_id}]),
                )
            )
        ).all()
        archived = 0
        recalculated = 0
        locked_kept = 0
        for memory_id, sources, locked in rows:
            remaining = [s for s in sources if s["doc_id"] != doc_id]
            if locked:
                await conn.execute(
                    memory_items_table.update()
                    .where(memory_items_table.c.memory_id == memory_id)
                    .values(sources=remaining)
                )
                locked_kept += 1
                continue
            if not remaining:
                await conn.execute(
                    memory_items_table.update()
                    .where(memory_items_table.c.memory_id == memory_id)
                    .values(sources=remaining, archived_at=func.now())
                )
                archived += 1
                continue
            new_confidence = min(
                1.0,
                max(s["confidence"] for s in remaining) + ALIAS_BOOST * (len(remaining) - 1),
            )
            await conn.execute(
                memory_items_table.update()
                .where(memory_items_table.c.memory_id == memory_id)
                .values(sources=remaining, confidence=new_confidence)
            )
            recalculated += 1
    return {"recalculated": recalculated, "archived": archived, "locked_kept": locked_kept}


async def mark_superseded(
    engine: AsyncEngine, memory_ids: list[uuid_lib.UUID], *, superseded_by: uuid_lib.UUID
) -> int:
    """Marca memorias episódicas como fusionadas en la semántica `superseded_by`
    (doc 04 §3 paso 5): no se borran, quedan auditables."""
    if not memory_ids:
        return 0
    async with engine.begin() as conn:
        result = await conn.execute(
            memory_items_table.update()
            .where(memory_items_table.c.memory_id.in_(memory_ids))
            .values(superseded_by=superseded_by)
        )
        return result.rowcount


async def insert_recommendation(
    engine: AsyncEngine,
    *,
    recommendation_id: uuid_lib.UUID,
    type: str,
    title: str,
    description: str,
    evidence: list[dict[str, Any]],
    target_entities: list[str],
    confidence: float,
    priority: int,
    status: str,
    source_event_id: str | None,
) -> None:
    """Escribe una `Recommendation` (doc 11 §2/§6, Sprint 22); `recommendations.store`
    (MCP) es el único llamador — el `RecommenderAgent` nunca importa esto
    directo (ADR-0005: los agentes solo hablan MCP)."""
    async with engine.begin() as conn:
        await conn.execute(
            recommendations_table.insert().values(
                recommendation_id=recommendation_id,
                type=type,
                title=title,
                description=description,
                evidence=evidence,
                target_entities=target_entities,
                confidence=confidence,
                priority=priority,
                status=status,
                source_event_id=source_event_id,
            )
        )


async def recent_seed_chunks(engine: AsyncEngine, *, limit: int) -> list[dict[str, Any]]:
    """Chunks recientes con embedding real, para sembrar candidatos de
    contradicción (Sprint 24, doc 11 §4) — devuelve `embedding` como
    `list[float]` real (vía el tipo `Vector` de la columna, no SQL textual,
    que no deserializa el vector de vuelta a Python). No acotado por el
    disparo real (`node_ids`/`relation_ids`) que debounceó — misma deuda
    documentada que `gaps_by_prerequisite` (Sprint 23)."""
    query = (
        select(
            chunks_table.c.chunk_id,
            chunks_table.c.doc_id,
            chunks_table.c.text,
            chunks_table.c.embedding,
            documents_table.c.title,
        )
        .select_from(
            chunks_table.join(documents_table, documents_table.c.doc_id == chunks_table.c.doc_id)
        )
        .where(chunks_table.c.embedding.is_not(None))
        .order_by(documents_table.c.created_at.desc(), chunks_table.c.position.asc())
        .limit(limit)
    )
    async with engine.connect() as conn:
        return [dict(row) for row in (await conn.execute(query)).mappings().all()]


def _format_vector(values: list[float]) -> str:
    """Literal pgvector: '[v1,v2,...]' (mismo formato que `search.py::_format_vector`,
    duplicado acá para no crear un import cruzado solo por una función de 1 línea)."""
    return "[" + ",".join(repr(float(value)) for value in values) + "]"


async def upsert_node_embedding(
    engine: AsyncEngine,
    *,
    node_id: str,
    canonical_name: str,
    node_type: str,
    embedding: list[float],
) -> None:
    """Persiste el embedding de un nodo del grafo (doc 12 §3) — se llama en el
    mismo commit que `merge_node` escribe/actualiza el nodo en Neo4j, para que
    la resolución de entidades indexada (`similar_nodes`) tenga cobertura
    completa sin re-embedear en cada llamada."""
    async with engine.begin() as conn:
        await conn.execute(
            text(
                """
                INSERT INTO node_embeddings
                    (node_id, canonical_name, node_type, embedding, updated_at)
                VALUES (:node_id, :canonical_name, :node_type, CAST(:embedding AS vector), now())
                ON CONFLICT (node_id) DO UPDATE SET
                    canonical_name = EXCLUDED.canonical_name,
                    node_type = EXCLUDED.node_type,
                    embedding = EXCLUDED.embedding,
                    updated_at = now()
                """
            ),
            {
                "node_id": node_id,
                "canonical_name": canonical_name,
                "node_type": node_type,
                "embedding": _format_vector(embedding),
            },
        )


_SIMILAR_NODES_SQL = text(
    """
    SELECT node_id, canonical_name, node_type,
           1 - (embedding <=> CAST(:qvec AS vector)) AS score
    FROM node_embeddings
    WHERE node_type = :node_type
      AND 1 - (embedding <=> CAST(:qvec AS vector)) >= :floor
    ORDER BY score DESC, node_id
    LIMIT :limit
    """
)


async def similar_nodes(
    engine: AsyncEngine,
    embedding: list[float],
    *,
    node_type: str,
    floor: float,
    limit: int = 5,
) -> list[dict[str, Any]]:
    """Candidatos de resolución de entidades (doc 12 §3): búsqueda ANN indexada
    (índice HNSW, migración 0010) contra los embeddings de nodo ya persistidos,
    reemplazando el loop de coseno en memoria de `graph_sync.py::_resolve_entity`
    sobre *todos* los nodos existentes de ese tipo. `floor` es una banda amplia
    para generar candidatos (el veredicto final lo da el LLM, no este score
    solo) — mismo principio que `search.py::similarity_band_chunks`."""
    params = {
        "qvec": _format_vector(embedding),
        "node_type": node_type,
        "floor": floor,
        "limit": limit,
    }
    async with engine.connect() as conn:
        result = await conn.execute(_SIMILAR_NODES_SQL, params)
        rows = result.mappings().all()
    return [dict(row) for row in rows]


async def has_active_recommendation(
    engine: AsyncEngine, *, type: str, target_entities: list[str]
) -> bool:
    """Guardarraíl contra duplicados (Sprint 23) y contra reaparición
    inmediata tras un descarte (Sprint 25, doc 11 §8): bloquea la
    regeneración mientras exista cualquier recomendación con la misma firma
    (`type` + `target_entities`) en estado `pending`, `accepted` o
    `dismissed` — solo `expired`/`superseded` no bloquean. Antes de Sprint 25
    (`has_pending_recommendation`) solo miraba `pending`; un descarte dejaba
    la firma libre para que la siguiente pasada la volviera a proponer."""
    sorted_entities = sorted(target_entities)
    query = select(recommendations_table.c.recommendation_id).where(
        recommendations_table.c.status.in_(["pending", "accepted", "dismissed"]),
        recommendations_table.c.type == type,
        recommendations_table.c.target_entities == sorted_entities,
    )
    async with engine.connect() as conn:
        return (await conn.execute(query)).first() is not None


async def has_active_gap(engine: AsyncEngine, *, node_ids: list[str]) -> bool:
    """Como `has_active_recommendation`, pero por solapamiento: una laguna agrupa
    varios nodos del mismo nombre y ese conjunto puede crecer entre pasadas, sin que
    por eso una laguna descartada deba volver."""
    query = select(recommendations_table.c.target_entities).where(
        recommendations_table.c.status.in_(["pending", "accepted", "dismissed"]),
        recommendations_table.c.type == "gap",
    )
    async with engine.connect() as conn:
        rows = (await conn.execute(query)).scalars().all()
    wanted = set(node_ids)
    return any(wanted & set(targets or []) for targets in rows)


async def count_recommendations_since(engine: AsyncEngine, *, type: str, since: datetime) -> int:
    query = (
        select(func.count())
        .select_from(recommendations_table)
        .where(recommendations_table.c.type == type, recommendations_table.c.created_at >= since)
    )
    async with engine.connect() as conn:
        return int((await conn.execute(query)).scalar_one())


async def gap_note_rows(engine: AsyncEngine) -> list[dict[str, Any]]:
    """Notas vivas con lo que necesita la señal de lagunas (doc 16 §3.3)."""
    query = select(
        documents_table.c.doc_id,
        documents_table.c.title,
        documents_table.c.source_id,
        documents_table.c.doc_type,
        documents_table.c.modified_at,
    ).where(documents_table.c.deleted_at.is_(None))
    async with engine.connect() as conn:
        return [dict(row) for row in (await conn.execute(query)).mappings().all()]


async def chunk_texts_for_docs(
    engine: AsyncEngine, doc_ids: list[uuid_lib.UUID]
) -> list[dict[str, Any]]:
    """Chunks (con su texto) de esos documentos, para citar evidencia."""
    query = (
        select(chunks_table.c.doc_id, chunks_table.c.chunk_id, chunks_table.c.text)
        .where(chunks_table.c.doc_id.in_(doc_ids))
        .order_by(chunks_table.c.doc_id, chunks_table.c.position)
    )
    async with engine.connect() as conn:
        return [dict(row) for row in (await conn.execute(query)).mappings().all()]


async def update_recommendation_status(
    engine: AsyncEngine,
    recommendation_id: uuid_lib.UUID,
    *,
    status: str,
    dismissed_reason: str | None,
) -> dict[str, Any] | None:
    """`PATCH /v1/recommendations/{id}` (doc 06 §2, doc 11 §8, Sprint 25):
    aceptar/descartar. Fija `resolved_at`; solo actúa sobre recomendaciones
    todavía `pending` (idempotente contra doble-click, no reescribe una ya
    resuelta) — mismo criterio que `archive_memory` (no reabre lo ya
    archivado)."""
    async with engine.begin() as conn:
        result = await conn.execute(
            recommendations_table.update()
            .where(
                recommendations_table.c.recommendation_id == recommendation_id,
                recommendations_table.c.status == "pending",
            )
            .values(status=status, dismissed_reason=dismissed_reason, resolved_at=func.now())
        )
        if result.rowcount == 0:
            return None
        row = (
            (
                await conn.execute(
                    select(*_RECOMMENDATION_COLUMNS).where(
                        recommendations_table.c.recommendation_id == recommendation_id
                    )
                )
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None


_RECOMMENDATION_COLUMNS = [
    recommendations_table.c.recommendation_id,
    recommendations_table.c.type,
    recommendations_table.c.title,
    recommendations_table.c.description,
    recommendations_table.c.evidence,
    recommendations_table.c.target_entities,
    recommendations_table.c.confidence,
    recommendations_table.c.priority,
    recommendations_table.c.status,
    recommendations_table.c.dismissed_reason,
    recommendations_table.c.source_event_id,
    recommendations_table.c.created_at,
    recommendations_table.c.resolved_at,
]


async def list_recommendations(
    engine: AsyncEngine,
    *,
    type: str | None = None,
    status: str | None = None,
    cursor: uuid_lib.UUID | None = None,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], uuid_lib.UUID | None]:
    """`GET /v1/recommendations?type=&status=` (doc 06 §2, Sprint 23) — mismo
    patrón de cursor que `list_memories`."""
    query = (
        select(*_RECOMMENDATION_COLUMNS)
        .order_by(recommendations_table.c.recommendation_id)
        .limit(limit)
    )
    if type is not None:
        query = query.where(recommendations_table.c.type == type)
    if status is not None:
        query = query.where(recommendations_table.c.status == status)
    if cursor is not None:
        query = query.where(recommendations_table.c.recommendation_id > cursor)
    async with engine.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    next_cursor = rows[-1]["recommendation_id"] if len(rows) == limit else None
    return rows, next_cursor


_MEMORY_PROPOSAL_COLUMNS = [
    memory_proposals_table.c.proposal_id,
    memory_proposals_table.c.query,
    memory_proposals_table.c.answer,
    memory_proposals_table.c.sources,
    memory_proposals_table.c.confidence,
    memory_proposals_table.c.status,
    memory_proposals_table.c.rejected_reason,
    memory_proposals_table.c.memory_id,
    memory_proposals_table.c.trace_id,
    memory_proposals_table.c.created_at,
    memory_proposals_table.c.resolved_at,
]


async def insert_memory_proposal(
    engine: AsyncEngine,
    *,
    proposal_id: uuid_lib.UUID,
    query: str,
    answer: str,
    sources: list[str],
    confidence: float,
    trace_id: str,
) -> None:
    """`memory.store` (MCP, `kos_mcp/tools/memory.py`) llama a esto cuando el
    intento llega sin `confirm=true` — en vez de perder el intento, queda acá
    para revisión humana (mitigación del riesgo documentado en
    `docs/deuda-tecnica.md`: el Planner nunca debe poder auto-aprobar una
    escritura de memoria)."""
    async with engine.begin() as conn:
        await conn.execute(
            memory_proposals_table.insert().values(
                proposal_id=proposal_id,
                query=query,
                answer=answer,
                sources=sources,
                confidence=confidence,
                status="pending",
                trace_id=trace_id,
            )
        )


async def list_memory_proposals(
    engine: AsyncEngine,
    *,
    status: str | None = None,
    cursor: uuid_lib.UUID | None = None,
    limit: int = 20,
) -> tuple[list[dict[str, Any]], uuid_lib.UUID | None]:
    """`GET /v1/memory/proposals?status=` — mismo patrón de cursor que
    `list_recommendations`."""
    query = (
        select(*_MEMORY_PROPOSAL_COLUMNS)
        .order_by(memory_proposals_table.c.proposal_id)
        .limit(limit)
    )
    if status is not None:
        query = query.where(memory_proposals_table.c.status == status)
    if cursor is not None:
        query = query.where(memory_proposals_table.c.proposal_id > cursor)
    async with engine.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    next_cursor = rows[-1]["proposal_id"] if len(rows) == limit else None
    return rows, next_cursor


async def update_memory_proposal_status(
    engine: AsyncEngine,
    proposal_id: uuid_lib.UUID,
    *,
    status: str,
    rejected_reason: str | None = None,
    memory_id: uuid_lib.UUID | None = None,
) -> dict[str, Any] | None:
    """`PATCH /v1/memory/proposals/{id}`: aprobar (`memory_id` ya escrito de
    verdad, ver `memory_proposal_service.resolve_proposal`) o rechazar. Solo
    actúa sobre propuestas todavía `pending` — idempotente contra doble-click,
    mismo criterio que `update_recommendation_status`."""
    async with engine.begin() as conn:
        result = await conn.execute(
            memory_proposals_table.update()
            .where(
                memory_proposals_table.c.proposal_id == proposal_id,
                memory_proposals_table.c.status == "pending",
            )
            .values(
                status=status,
                rejected_reason=rejected_reason,
                memory_id=memory_id,
                resolved_at=func.now(),
            )
        )
        if result.rowcount == 0:
            return None
        row = (
            (
                await conn.execute(
                    select(*_MEMORY_PROPOSAL_COLUMNS).where(
                        memory_proposals_table.c.proposal_id == proposal_id
                    )
                )
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None


async def get_memory_proposal(
    engine: AsyncEngine, proposal_id: uuid_lib.UUID
) -> dict[str, Any] | None:
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    select(*_MEMORY_PROPOSAL_COLUMNS).where(
                        memory_proposals_table.c.proposal_id == proposal_id
                    )
                )
            )
            .mappings()
            .first()
        )
        return dict(row) if row is not None else None


async def insert_plan(engine: AsyncEngine, plan: Plan) -> None:
    """Persiste un `Plan` ya ejecutado (doc 03 §3 regla 3, Sprint 19) — escritura
    síncrona desde `query_service.answer_query`, no un job en background: el
    caller necesita `plan.plan_id` consultable de inmediato vía
    `GET /v1/plans/{id}`, sin condición de carrera."""
    async with engine.begin() as conn:
        await conn.execute(
            plans_table.insert().values(
                plan_id=plan.plan_id,
                query=plan.query,
                steps=[step.model_dump(mode="json") for step in plan.steps],
                post=[step.model_dump(mode="json") for step in plan.post],
                degraded=plan.degraded,
                degraded_reason=plan.degraded_reason,
                elapsed_ms=plan.elapsed_ms,
                trace_id=plan.trace_id,
                created_at=plan.created_at,
            )
        )


_PLAN_COLUMNS = [
    plans_table.c.plan_id,
    plans_table.c.query,
    plans_table.c.steps,
    plans_table.c.post,
    plans_table.c.degraded,
    plans_table.c.degraded_reason,
    plans_table.c.elapsed_ms,
    plans_table.c.trace_id,
    plans_table.c.created_at,
]


async def get_plan(engine: AsyncEngine, plan_id: uuid_lib.UUID) -> dict[str, Any] | None:
    async with engine.connect() as conn:
        row = (
            (await conn.execute(select(*_PLAN_COLUMNS).where(plans_table.c.plan_id == plan_id)))
            .mappings()
            .first()
        )
        return dict(row) if row else None


async def list_plans(
    engine: AsyncEngine,
    *,
    cursor: datetime | None = None,
    limit: int = 20,
    degraded_only: bool = False,
) -> tuple[list[dict[str, Any]], datetime | None]:
    """Lista liviana de planes recientes (doc 06 §2 addendum 2026-08-21) — sin
    `steps`/`post`, para la vista "planes recientes" de Trazas y para no traer
    JSONB potencialmente grande solo para listar. Cursor por `created_at`
    (keyset descendente): a diferencia de `list_memories`/`list_recommendations`
    (keyset sobre PK ascendente), acá lo que importa es la recencia, no un orden
    estable de inserción — de ahí el índice nuevo `ix_plans_created_at`."""
    columns = [
        plans_table.c.plan_id,
        plans_table.c.query,
        plans_table.c.degraded,
        plans_table.c.degraded_reason,
        plans_table.c.elapsed_ms,
        plans_table.c.trace_id,
        plans_table.c.created_at,
    ]
    query = select(*columns).order_by(plans_table.c.created_at.desc()).limit(limit)
    if degraded_only:
        query = query.where(plans_table.c.degraded.is_(True))
    if cursor is not None:
        query = query.where(plans_table.c.created_at < cursor)
    async with engine.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    next_cursor = rows[-1]["created_at"] if len(rows) == limit else None
    return rows, next_cursor


async def _plan_window_summary(conn: Any, *, start: datetime, end: datetime) -> dict[str, Any]:
    query = select(
        func.count().label("total"),
        func.count().filter(plans_table.c.degraded).label("degraded"),
        func.coalesce(func.avg(plans_table.c.elapsed_ms), 0.0).label("avg_ms"),
    ).where(plans_table.c.created_at >= start, plans_table.c.created_at < end)
    row = (await conn.execute(query)).mappings().first()
    return dict(row) if row else {"total": 0, "degraded": 0, "avg_ms": 0.0}


async def _plan_window_tokens(conn: Any, *, start: datetime, end: datetime) -> int:
    query = text(
        """
        SELECT coalesce(sum((step->'cost'->>'tokens')::int), 0) AS total_tokens
        FROM plans, jsonb_array_elements(steps) AS step
        WHERE created_at >= :start AND created_at < :end
          AND step->'cost' IS NOT NULL
        """
    )
    row = (await conn.execute(query, {"start": start, "end": end})).mappings().first()
    return int(row["total_tokens"]) if row else 0


async def _plan_window_degradation(
    conn: Any, *, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    query = (
        select(plans_table.c.degraded_reason, func.count().label("count"))
        .where(
            plans_table.c.created_at >= start,
            plans_table.c.created_at < end,
            plans_table.c.degraded.is_(True),
        )
        .group_by(plans_table.c.degraded_reason)
    )
    return [dict(row) for row in (await conn.execute(query)).mappings().all()]


async def _plan_window_agents(conn: Any, *, start: datetime, end: datetime) -> list[dict[str, Any]]:
    query = text(
        """
        SELECT step->>'agent' AS agent, count(*) AS count
        FROM plans, jsonb_array_elements(steps) AS step
        WHERE created_at >= :start AND created_at < :end
        GROUP BY agent
        ORDER BY count DESC
        """
    )
    rows = (await conn.execute(query, {"start": start, "end": end})).mappings().all()
    return [dict(row) for row in rows if row["agent"]]


async def _plan_window_agent_latency(
    conn: Any, *, start: datetime, end: datetime
) -> list[dict[str, Any]]:
    """Promedio de `cost.ms` por agente (mismo criterio de deuda que
    `_plan_window_agents`: `count` acá cuenta pasos con `cost.ms` presente, no
    el total de pasos del agente — un paso degradado no siempre trae `cost`)."""
    query = text(
        """
        SELECT step->>'agent' AS agent,
               avg((step->'cost'->>'ms')::float) AS avg_ms,
               count(*) AS count
        FROM plans, jsonb_array_elements(steps) AS step
        WHERE created_at >= :start AND created_at < :end
          AND step->'cost'->>'ms' IS NOT NULL
        GROUP BY agent
        ORDER BY avg_ms DESC
        """
    )
    rows = (await conn.execute(query, {"start": start, "end": end})).mappings().all()
    return [dict(row) for row in rows if row["agent"]]


async def _plan_window_latency(
    conn: Any, *, start: datetime, end: datetime, bucket: Literal["hour", "day"]
) -> list[dict[str, Any]]:
    trunc = func.date_trunc(bucket, plans_table.c.created_at).label("bucket")
    avg_ms = func.avg(plans_table.c.elapsed_ms).label("avg_ms")
    query = (
        select(trunc, avg_ms, func.count().label("count"))
        .where(plans_table.c.created_at >= start, plans_table.c.created_at < end)
        .group_by(trunc)
        .order_by(trunc)
    )
    return [dict(row) for row in (await conn.execute(query)).mappings().all()]


async def plan_metrics(
    engine: AsyncEngine, *, since: datetime, bucket: Literal["hour", "day"] = "hour"
) -> dict[str, Any]:
    """Métricas agregadas del Planner (doc 06 §2 addendum 2026-08-21): corre las
    mismas agregaciones sobre la ventana actual (`[since, now]`) y la ventana
    anterior de igual duración (`[since - Δ, since]`) para poder calcular deltas
    e insights deterministas (`compute_insights`, sin LLM) — ver
    `packages/core/src/kos_core/schemas/plan_metrics.py`."""
    now = datetime.now(UTC)
    span = now - since
    previous_since = since - span

    async with engine.connect() as conn:
        current_raw = await _plan_window_summary(conn, start=since, end=now)
        current_tokens = await _plan_window_tokens(conn, start=since, end=now)
        latency_rows = await _plan_window_latency(conn, start=since, end=now, bucket=bucket)
        degradation_rows = await _plan_window_degradation(conn, start=since, end=now)
        agent_rows = await _plan_window_agents(conn, start=since, end=now)
        agent_latency_rows = await _plan_window_agent_latency(conn, start=since, end=now)

        previous_raw = await _plan_window_summary(conn, start=previous_since, end=since)
        previous_tokens = await _plan_window_tokens(conn, start=previous_since, end=since)

    current_total = current_raw["total"]
    current = PeriodSummary(
        total_plans=current_total,
        degraded_plans=current_raw["degraded"],
        degradation_rate=(current_raw["degraded"] / current_total) if current_total else 0.0,
        avg_latency_ms=float(current_raw["avg_ms"]),
        total_tokens=current_tokens,
    )
    previous = None
    if previous_raw["total"] > 0:
        previous = PeriodSummary(
            total_plans=previous_raw["total"],
            degraded_plans=previous_raw["degraded"],
            degradation_rate=previous_raw["degraded"] / previous_raw["total"],
            avg_latency_ms=float(previous_raw["avg_ms"]),
            total_tokens=previous_tokens,
        )

    agent_distribution = [
        AgentDistribution(agent=row["agent"], count=row["count"]) for row in agent_rows
    ]
    insights = compute_insights(
        current=current, previous=previous, agent_distribution=agent_distribution
    )

    return {
        "since": since,
        "current_period": current,
        "previous_period": previous,
        "latency": [
            LatencyBucket(bucket=row["bucket"], avg_ms=float(row["avg_ms"]), count=row["count"])
            for row in latency_rows
        ],
        "degradation_by_reason": [
            DegradationBreakdown(reason=row["degraded_reason"], count=row["count"])
            for row in degradation_rows
        ],
        "agent_distribution": agent_distribution,
        "agent_latency": [
            AgentLatency(agent=row["agent"], avg_ms=float(row["avg_ms"]), count=row["count"])
            for row in agent_latency_rows
        ],
        "insights": insights,
    }


# Ventanas de las métricas de negocio de `/metrics` (doc 09 §6). Se calculan en
# cada scrape desde Postgres — no son contadores en memoria — para que
# sobrevivan a reinicios y al modelo cron de Railway (ADR-0009: la API duerme y
# el worker sale al drenar), donde un contador de proceso se perdería.
BUSINESS_PLAN_WINDOWS: dict[str, timedelta] = {"24h": timedelta(hours=24), "7d": timedelta(days=7)}
BUSINESS_RECOMMENDATION_WINDOWS: dict[str, timedelta] = {
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}


async def business_metrics_snapshot(
    engine: AsyncEngine, *, now: datetime | None = None
) -> dict[str, Any]:
    """Foto de las métricas de negocio del Planner, los agentes y el Recomendador.

    Reusa las agregaciones de `plan_metrics` (`_plan_window_*`) sobre ventanas
    fijas y suma las de `recommendations` y las pasadas del Recomendador
    (`cron_runs` con `job=RECOMMENDER_JOB`). Devuelve tipos simples (sin schemas
    de Prometheus): `kos_core.observability.record_business_snapshot` la vuelca
    a los gauges. `last_created_at` y `last_run_at` son `None` si nunca hubo
    ninguna recomendación / pasada."""
    now = now or datetime.now(UTC)
    plans: dict[str, dict[str, Any]] = {}
    async with engine.connect() as conn:
        for label, span in BUSINESS_PLAN_WINDOWS.items():
            start = now - span
            plans[label] = {
                "summary": await _plan_window_summary(conn, start=start, end=now),
                "degradation": await _plan_window_degradation(conn, start=start, end=now),
                "agents": await _plan_window_agents(conn, start=start, end=now),
                "agent_latency": await _plan_window_agent_latency(conn, start=start, end=now),
            }
        recommender_runs: dict[str, list[dict[str, Any]]] = {}
        for label, span in BUSINESS_RECOMMENDATION_WINDOWS.items():
            run_rows = (
                (
                    await conn.execute(
                        select(cron_runs_table.c.status, func.count().label("count"))
                        .where(
                            cron_runs_table.c.job == RECOMMENDER_JOB,
                            cron_runs_table.c.started_at >= now - span,
                        )
                        .group_by(cron_runs_table.c.status)
                    )
                )
                .mappings()
                .all()
            )
            recommender_runs[label] = [dict(row) for row in run_rows]
        last_recommender_run_at = (
            await conn.execute(
                select(func.max(cron_runs_table.c.started_at)).where(
                    cron_runs_table.c.job == RECOMMENDER_JOB
                )
            )
        ).scalar_one()
        by_group = (
            (
                await conn.execute(
                    select(
                        recommendations_table.c.type,
                        recommendations_table.c.status,
                        func.count().label("count"),
                    ).group_by(recommendations_table.c.type, recommendations_table.c.status)
                )
            )
            .mappings()
            .all()
        )
        created_columns = [
            func.count()
            .filter(recommendations_table.c.created_at >= now - span)
            .label(f"created_{label}")
            for label, span in BUSINESS_RECOMMENDATION_WINDOWS.items()
        ]
        created_row = (
            (
                await conn.execute(
                    select(
                        *created_columns,
                        func.max(recommendations_table.c.created_at).label("last_created_at"),
                    )
                )
            )
            .mappings()
            .one()
        )
    return {
        "plans": plans,
        "recommender": {"runs": recommender_runs, "last_run_at": last_recommender_run_at},
        "recommendations": {
            "by_group": [dict(row) for row in by_group],
            "created": {
                label: int(created_row[f"created_{label}"])
                for label in BUSINESS_RECOMMENDATION_WINDOWS
            },
            "last_created_at": created_row["last_created_at"],
        },
    }


async def insert_conversation(engine: AsyncEngine, conversation: Conversation) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            conversations_table.insert().values(
                conversation_id=conversation.conversation_id,
                title=conversation.title,
                created_at=conversation.created_at,
                updated_at=conversation.updated_at,
                archived_at=conversation.archived_at,
            )
        )


async def insert_message(engine: AsyncEngine, message: Message) -> None:
    async with engine.begin() as conn:
        await conn.execute(
            messages_table.insert().values(
                message_id=message.message_id,
                conversation_id=message.conversation_id,
                role=message.role.value,
                content=message.content,
                plan_id=message.plan_id,
                evidence=[ev.model_dump(mode="json") for ev in message.evidence],
                confidence=message.confidence,
                degraded=message.degraded,
                created_at=message.created_at,
            )
        )


async def touch_conversation(
    engine: AsyncEngine, conversation_id: uuid_lib.UUID, *, title: str | None = None
) -> None:
    """Actualiza `updated_at` en cada turno; fija `title` solo la primera vez
    (mientras siga `NULL`) — nunca se reescribe con preguntas posteriores."""
    async with engine.begin() as conn:
        if title is not None:
            await conn.execute(
                conversations_table.update()
                .where(
                    conversations_table.c.conversation_id == conversation_id,
                    conversations_table.c.title.is_(None),
                )
                .values(title=title, updated_at=func.now())
            )
        await conn.execute(
            conversations_table.update()
            .where(conversations_table.c.conversation_id == conversation_id)
            .values(updated_at=func.now())
        )


async def get_conversation(
    engine: AsyncEngine, conversation_id: uuid_lib.UUID
) -> dict[str, Any] | None:
    async with engine.connect() as conn:
        row = (
            (
                await conn.execute(
                    select(conversations_table).where(
                        conversations_table.c.conversation_id == conversation_id
                    )
                )
            )
            .mappings()
            .first()
        )
        return dict(row) if row else None


_MESSAGE_COLUMNS = [
    messages_table.c.message_id,
    messages_table.c.conversation_id,
    messages_table.c.role,
    messages_table.c.content,
    messages_table.c.plan_id,
    messages_table.c.evidence,
    messages_table.c.confidence,
    messages_table.c.degraded,
    messages_table.c.created_at,
]


async def list_messages(
    engine: AsyncEngine, conversation_id: uuid_lib.UUID
) -> list[dict[str, Any]]:
    """Orden cronológico ascendente (a diferencia del resto de los listados del
    proyecto, que muestran lo más reciente primero): una conversación se lee en
    el orden en que ocurrió, no al revés."""
    query = (
        select(*_MESSAGE_COLUMNS)
        .where(messages_table.c.conversation_id == conversation_id)
        .order_by(messages_table.c.created_at.asc())
    )
    async with engine.connect() as conn:
        return [dict(row) for row in (await conn.execute(query)).mappings().all()]


async def list_conversations(
    engine: AsyncEngine,
    *,
    cursor: datetime | None = None,
    limit: int = 20,
    include_archived: bool = False,
) -> tuple[list[dict[str, Any]], datetime | None]:
    """Keyset sobre `updated_at` DESC (más recientemente activa primero) — a
    diferencia de `list_memories`/`list_recommendations`, que ordenan por PK
    ascendente; acá lo relevante es qué conversación se tocó últimamente."""
    query = (
        select(conversations_table).order_by(conversations_table.c.updated_at.desc()).limit(limit)
    )
    if not include_archived:
        query = query.where(conversations_table.c.archived_at.is_(None))
    if cursor is not None:
        query = query.where(conversations_table.c.updated_at < cursor)
    async with engine.connect() as conn:
        rows = [dict(row) for row in (await conn.execute(query)).mappings().all()]
    next_cursor = rows[-1]["updated_at"] if len(rows) == limit else None
    return rows, next_cursor


async def archive_conversation(engine: AsyncEngine, conversation_id: uuid_lib.UUID) -> bool:
    """Mismo patrón idempotente que `archive_memory`: archivado, nunca borrado
    físico; no reabre una conversación ya archivada."""
    async with engine.begin() as conn:
        result = await conn.execute(
            conversations_table.update()
            .where(
                conversations_table.c.conversation_id == conversation_id,
                conversations_table.c.archived_at.is_(None),
            )
            .values(archived_at=func.now())
        )
        return result.rowcount > 0


# --- doc 12 §10: aristas estructurales y por co-ocurrencia (determinístico, sin LLM) ---


async def resolve_note_targets(
    engine: AsyncEngine, *, connector: str, targets: list[str]
) -> dict[str, dict[str, Any]]:
    """Resuelve destinos de `[[wikilinks]]` (doc 12 §10.4.2) a documentos reales
    del mismo conector. Un `[[Docker]]` apunta a la nota cuyo `title` (stem del
    archivo) es "Docker"; un `[[Carpeta/Nota]]` a la del `source_id`
    "Carpeta/Nota.md". Devuelve solo los destinos que resolvieron a UN documento
    — un título ambiguo (varias notas con el mismo nombre) se trata como link
    colgante (métrica doc 12 §10.7), no se adivina.

    El `title` no siempre es el stem: una nota con H1 o frontmatter propio
    (`_MOCs/Universidad MOC.md` → "🎓 Universidad — MOC") solo se encuentra por
    el último segmento del `source_id`, que es como la enlaza `[[Universidad MOC]]`
    (254 enlaces colgantes en el vault real hasta el 2026-10-07)."""
    if not targets:
        return {}
    uniq = list(dict.fromkeys(t.strip() for t in targets if t and t.strip()))
    source_id_guesses = [*uniq, *(f"{t}.md" for t in uniq)]
    _source_id_basename = func.regexp_replace(documents_table.c.source_id, "^.*/", "")
    query = select(
        documents_table.c.doc_id,
        documents_table.c.title,
        documents_table.c.source_id,
    ).where(
        documents_table.c.connector == connector,
        documents_table.c.deleted_at.is_(None),
        (documents_table.c.title.in_(uniq))
        | (documents_table.c.source_id.in_(source_id_guesses))
        | (_source_id_basename.in_(source_id_guesses)),
    )
    async with engine.connect() as conn:
        rows = [dict(r) for r in (await conn.execute(query)).mappings().all()]

    by_target: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        keys = {row["title"], row["source_id"]}
        basename = row["source_id"].rsplit("/", 1)[-1]
        keys.add(basename)
        for key in (row["source_id"], basename):
            if key.endswith(".md"):
                keys.add(key[:-3])
        for target in uniq:
            if target in keys:
                by_target.setdefault(target, []).append(row)
    return {target: matches[0] for target, matches in by_target.items() if len(matches) == 1}


_DOCS_SHARING_KEYWORDS_SQL = text(
    """
    SELECT doc_id, title, source_id,
           (SELECT count(*) FROM jsonb_array_elements_text(keywords) k
            WHERE k.value = ANY(:keywords)) AS shared
    FROM documents
    WHERE connector = :connector
      AND deleted_at IS NULL
      AND doc_id <> :doc_id
      AND keywords ?| :keywords
    ORDER BY shared DESC, doc_id
    LIMIT :limit
    """
)


async def docs_sharing_keywords(
    engine: AsyncEngine,
    *,
    connector: str,
    doc_id: uuid_lib.UUID,
    keywords: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    """Otros documentos del conector que comparten al menos un tag con este
    (doc 12 §10.4.4). `limit` acota el fan-out para no generar un componente
    completo por cada tag masivo."""
    clean = list(dict.fromkeys(k for k in keywords if k))
    if not clean:
        return []
    params = {
        "connector": connector,
        "doc_id": doc_id,
        "keywords": clean,
        "limit": limit,
    }
    async with engine.connect() as conn:
        rows = (await conn.execute(_DOCS_SHARING_KEYWORDS_SQL, params)).mappings().all()
    return [dict(row) for row in rows]


_COOCCURRENCE_SQL = """
WITH exploded AS (
    SELECT c.doc_id, c.chunk_id, e.value AS node_id
    FROM chunks c
    CROSS JOIN LATERAL jsonb_array_elements_text(c.entity_node_ids) AS e(value)
    {chunk_filter}
),
pairs AS (
    SELECT a.chunk_id, a.doc_id,
           LEAST(a.node_id, b.node_id) AS node_a,
           GREATEST(a.node_id, b.node_id) AS node_b
    FROM exploded a
    JOIN exploded b ON a.chunk_id = b.chunk_id AND a.node_id < b.node_id
)
SELECT node_a, node_b,
       count(*) AS n_chunks,
       count(DISTINCT doc_id) AS n_docs
FROM pairs
{pair_filter}
GROUP BY node_a, node_b
HAVING count(*) >= :min_chunks AND count(DISTINCT doc_id) >= :min_docs
ORDER BY n_chunks DESC
LIMIT :limit
"""


async def cooccurring_node_pairs(
    engine: AsyncEngine,
    *,
    min_chunks: int,
    min_docs: int,
    limit: int,
    touching_node_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Pares de nodos que aparecen juntos en el mismo chunk (doc 12 §10.5),
    agregados sobre `chunks.entity_node_ids`. Filtra a pares vistos en
    `>= min_chunks` chunks de `>= min_docs` documentos distintos — el piso de
    documentos evita elevar a relación lo que es una lista dentro de una sola
    nota. `touching_node_ids` restringe el cálculo a pares que incluyen alguno
    de esos nodos (pasada incremental tras un `graph_sync`); sin él, es la
    pasada completa del backfill."""
    params: dict[str, Any] = {
        "min_chunks": min_chunks,
        "min_docs": min_docs,
        "limit": limit,
    }
    chunk_filter = ""
    pair_filter = ""
    if touching_node_ids:
        params["touching"] = list(dict.fromkeys(touching_node_ids))
        chunk_filter = "WHERE c.entity_node_ids ?| :touching"
        pair_filter = "WHERE node_a = ANY(:touching) OR node_b = ANY(:touching)"
    sql = text(_COOCCURRENCE_SQL.format(chunk_filter=chunk_filter, pair_filter=pair_filter))
    async with engine.connect() as conn:
        rows = (await conn.execute(sql, params)).mappings().all()
    return [dict(row) for row in rows]
