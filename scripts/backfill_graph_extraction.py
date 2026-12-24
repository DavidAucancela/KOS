"""Backfill del grafo con el pipeline nuevo (doc 12 §6): re-extrae entidades y
relaciones (resolución indexada — PR 1, por chunk — PR 2, cross-documento —
PR 3) para los documentos ya ingeridos, sin re-fetch/re-embed/re-resumen —
`kos reindex` (doc 05 §5, `scripts/kos_reindex.py`) rehace todo el pipeline
desde la fuente, trabajo que acá no hace falta: los chunks y sus embeddings
en Postgres ya son correctos, solo cambió cómo se extraen entidades/relaciones
a partir de ellos.

Llama directo `_async_graph_sync`/`_async_discover_cross_document_relations`,
sin pasar por Celery (mismo criterio que `scripts/backfill_node_embeddings.py`,
PR 1): un `.delay()` sin worker corriendo solo encola, no ejecuta.

Idempotente por diseño (MERGE en Neo4j, doc 02 §4, ADR-0003) — correr de
nuevo (o interrumpir a mitad de camino y retomar con `--limit`) no duplica
nada, solo reescribe lo mismo o suma evidencia nueva.

Costo esperado: cada chunk es como mínimo una llamada LLM (entidades), más
relaciones intra-documento y cross-documento cuando aplica — medido ~70 s por
documento contra `llama3.2` local (~15 h para el vault completo).

Reanudable (doc 16 §3.7): cada documento terminado se anota en un archivo de
progreso (JSON por línea) y una corrida nueva salta los que ya terminaron bien.
`--limit N` procesa los próximos N pendientes (antes tomaba siempre el mismo
prefijo); `--solo-fallidas` reintenta solo los que fallaron. Cada documento se
reintenta una vez ante un error (el LLM local timeoutea a menudo); conviene
subir `OLLAMA_TIMEOUT_SECONDS` para la corrida larga.

Uso:
    uv run python scripts/backfill_graph_extraction.py                 # todo lo pendiente
    uv run python scripts/backfill_graph_extraction.py --limit 30      # los próximos 30
    uv run python scripts/backfill_graph_extraction.py --solo-fallidas # reintentar fallidos
"""

from __future__ import annotations

import argparse
import asyncio
import json
import time
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select

from kos_core.config import get_settings
from kos_core.storage import neo4j as neo4j_storage
from kos_core.storage.postgres import create_engine, documents_table
from kos_workers.tasks.cross_doc_relations import _async_discover_cross_document_relations
from kos_workers.tasks.graph_sync import _async_graph_sync, sync_cooccurrence_relations

DEFAULT_PROGRESS_PATH = Path("backups/backfill_progress.jsonl")
ATTEMPTS_PER_DOCUMENT = 2


async def _active_doc_ids() -> list[uuid.UUID]:
    settings = get_settings()
    engine = create_engine(settings)
    try:
        query = (
            select(documents_table.c.doc_id)
            .where(documents_table.c.deleted_at.is_(None))
            .order_by(documents_table.c.doc_id)
        )
        async with engine.connect() as conn:
            return list((await conn.execute(query)).scalars().all())
    finally:
        await engine.dispose()


def load_progress(path: Path) -> dict[str, str]:
    """Último estado (`ok`/`failed`) por doc_id según el archivo de progreso."""
    status: dict[str, str] = {}
    if not path.exists():
        return status
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            entry = json.loads(line)
            status[entry["doc_id"]] = entry["status"]
    return status


def select_pending(
    doc_ids: list[uuid.UUID], progress: dict[str, str], *, only_failed: bool, limit: int | None
) -> list[uuid.UUID]:
    """Documentos a procesar en esta corrida: nunca los que ya terminaron bien."""
    if only_failed:
        pending = [d for d in doc_ids if progress.get(str(d)) == "failed"]
    else:
        pending = [d for d in doc_ids if progress.get(str(d)) != "ok"]
    return pending if limit is None else pending[:limit]


def _record(path: Path, doc_id: uuid.UUID, status: str, **extra: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    entry = {"doc_id": str(doc_id), "status": status, "at": datetime.now(UTC).isoformat(), **extra}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, ensure_ascii=False) + "\n")


async def _process(doc_id: uuid.UUID) -> tuple[dict[str, Any], dict[str, int]]:
    result = await _async_graph_sync(doc_id)
    cross_doc = {"chunks_checked": 0, "relations_written": 0}
    if result.get("synced") and result.get("chunk_ids"):
        cross_doc = await _async_discover_cross_document_relations(
            doc_id=result["doc_id"], chunk_ids=result["chunk_ids"]
        )
    return result, cross_doc


async def _backfill(limit: int | None, only_failed: bool, progress_path: Path) -> None:
    progress = load_progress(progress_path)
    all_ids = await _active_doc_ids()
    doc_ids = select_pending(all_ids, progress, only_failed=only_failed, limit=limit)
    done = sum(1 for status in progress.values() if status == "ok")
    print(
        f"Backfill: {len(doc_ids)} documento(s) en esta corrida "
        f"({done} ya terminados de {len(all_ids)}; progreso en {progress_path})"
    )
    failed = 0
    for i, doc_id in enumerate(doc_ids, 1):
        started = time.perf_counter()
        error: BaseException | None = None
        for _attempt in range(ATTEMPTS_PER_DOCUMENT):
            try:
                result, cross_doc = await _process(doc_id)
                error = None
                break
            except Exception as exc:  # el LLM local timeoutea a menudo (doc 12 §10.2)
                error = exc
        seconds = round(time.perf_counter() - started, 1)
        if error is not None:
            failed += 1
            _record(progress_path, doc_id, "failed", error=f"{type(error).__name__}: {error}")
            print(f"[{i}/{len(doc_ids)}] {doc_id}: FALLÓ ({type(error).__name__}) — se salta")
            continue
        structural = result.get("structural") or {}
        _record(
            progress_path,
            doc_id,
            "ok",
            seconds=seconds,
            note_kind=result.get("note_kind"),
            extraction_issues=result.get("extraction_issues", []),
            entities=result.get("entities", 0),
            relations=result.get("relations", 0),
        )
        print(
            f"[{i}/{len(doc_ids)}] {doc_id} ({result.get('note_kind', '?')}, {seconds}s): "
            f"{result.get('entities', 0)} entidades, {result.get('relations', 0)} relaciones LLM, "
            f"estructural: {sum(structural.values())}, "
            f"cross-doc: {cross_doc['chunks_checked']} revisados/"
            f"{cross_doc['relations_written']} nuevas"
        )

    if failed:
        print(f"({failed} documento(s) fallaron — reintentar con --solo-fallidas)")

    # doc 12 §10.5: pasada completa de co-ocurrencia al final, sobre todo
    # `chunks.entity_node_ids` ya poblado (no por documento).
    print("Pasada de co-ocurrencia de entidades (doc 12 §10.5)...")
    settings = get_settings()
    engine = create_engine(settings)
    driver = neo4j_storage.create_driver(settings)
    try:
        written = await sync_cooccurrence_relations(driver, engine, touching_node_ids=None)
        print(f"Co-ocurrencia: {written} aristas RELATED_TO")
    finally:
        await driver.close()
        await engine.dispose()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--limit", type=int, default=None, help="Procesa solo los próximos N pendientes"
    )
    parser.add_argument(
        "--solo-fallidas", action="store_true", help="Reintenta solo los documentos que fallaron"
    )
    parser.add_argument("--progress", type=Path, default=DEFAULT_PROGRESS_PATH)
    args = parser.parse_args()
    asyncio.run(_backfill(args.limit, args.solo_fallidas, args.progress))


if __name__ == "__main__":
    main()
