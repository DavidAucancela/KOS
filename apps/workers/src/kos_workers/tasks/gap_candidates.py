"""Lectura de candidatos de laguna y su evidencia (doc 16 §3.3/§3.4). Solo lee: lo
usan la tarea del Recomendador y `scripts/preview_gaps.py`."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from kos_core.config import get_settings
from kos_core.gaps import GapCandidate, NoteInfo, is_listing, quote_around, rank_gaps
from kos_core.schemas.agents import EvidenceRef
from kos_core.storage import neo4j as neo4j_storage
from kos_core.storage import postgres as postgres_storage

MAX_EVIDENCE_NOTES = 5


async def load_gaps(
    driver: Any, engine: Any, *, now: datetime | None = None
) -> tuple[list[GapCandidate], dict[str, NoteInfo]]:
    entities = await neo4j_storage.mention_entities(driver)
    kinds = await neo4j_storage.note_kinds(driver)
    notes = [
        NoteInfo(**row, note_kind=kinds.get(str(row["doc_id"])))
        for row in await postgres_storage.gap_note_rows(engine)
    ]
    ranked = rank_gaps(
        entities,
        notes,
        now=now or datetime.now(UTC),
        focus=get_settings().kos_gap_focus.split(","),
    )
    return ranked, {str(note.doc_id): note for note in notes}


async def gap_evidence(
    engine: Any, candidate: GapCandidate, notes: dict[str, NoteInfo]
) -> list[EvidenceRef]:
    """Hasta `MAX_EVIDENCE_NOTES` notas donde el nombre aparece en el texto. Una nota
    que no lo nombra literalmente no se cita, y un listado de temas tampoco."""
    topics = get_settings().kos_gap_focus.split(",")
    chunks: dict[str, list[dict[str, Any]]] = {}
    for row in await postgres_storage.chunk_texts_for_docs(engine, candidate.doc_ids):
        chunks.setdefault(str(row["doc_id"]), []).append(row)
    evidence: list[EvidenceRef] = []
    for doc_id in candidate.doc_ids:
        if is_listing(" ".join(r["text"] for r in chunks.get(str(doc_id), [])), topics):
            continue
        for row in chunks.get(str(doc_id), []):
            quote = quote_around(row["text"], [candidate.name, candidate.key])
            if quote is None:
                continue
            note = notes[str(doc_id)]
            evidence.append(
                EvidenceRef(
                    doc_id=doc_id,
                    chunk_id=row["chunk_id"],
                    quote=quote,
                    title=note.title,
                    source_id=note.source_id,
                )
            )
            break
        if len(evidence) >= MAX_EVIDENCE_NOTES:
            break
    return evidence
