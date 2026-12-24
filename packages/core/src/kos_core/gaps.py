"""Señal de lagunas "lo mencionas mucho, no tiene nota propia" (doc 16 §3.3).

Funciones puras: reciben lo ya leído de Neo4j (entidades) y Postgres (notas) y
devuelven candidatos ordenados. No conocen ninguna fuente concreta (ADR-0001).
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import PurePosixPath
from typing import Any
from uuid import UUID

from pydantic import BaseModel

from kos_core.ontology import NODE_TYPES, canonicalize

MIN_NOTES = 4  # sin tuning todavía (doc 16 §3.3)
RECENT_WINDOW = timedelta(weeks=4)
# Notas que no cuentan como mención: un índice o una plantilla nombran, no explican.
_UNCOUNTED_NOTE_KINDS = frozenset({"indice", "plantilla"})

# Términos demasiado genéricos para proponer una nota. Ampliable.
_GENERIC_WORDS = (
    "IA", "inteligencia artificial", "seguridad", "usuario", "usuarios", "user", "users",
    "sistema", "sistemas",
    "backend", "frontend", "datos", "información", "proyecto", "tarea", "evento", "nota",
    "documento", "archivo", "código", "aplicación", "app", "servidor", "cliente", "API",
    "artículo", "tutorial", "ejemplo", "clase", "curso", "tema", "web", "software",
)  # fmt: skip
GENERIC_TERMS = frozenset(canonicalize(term) for term in (*_GENERIC_WORDS, *NODE_TYPES))


class NoteInfo(BaseModel):
    """Lo que la señal necesita saber de cada nota."""

    doc_id: UUID
    title: str | None = None
    source_id: str = ""
    doc_type: str = "content"
    note_kind: str | None = None
    modified_at: datetime | None = None


class GapCandidate(BaseModel):
    key: str
    name: str
    node_ids: list[str]
    doc_ids: list[UUID]
    """Notas que la mencionan, las más recientes primero."""
    total: int
    recent: int


def own_note_keys(notes: Iterable[NoteInfo]) -> set[str]:
    """Nombres que ya tienen nota: título y nombre de archivo (sin carpeta)."""
    keys: set[str] = set()
    for note in notes:
        keys.add(canonicalize(PurePosixPath(note.source_id).stem))
        if note.title:
            keys.add(canonicalize(note.title))
    keys.discard("")
    return keys


def rank_gaps(
    entities: Iterable[dict[str, Any]],
    notes: Iterable[NoteInfo],
    *,
    now: datetime,
    min_notes: int = MIN_NOTES,
) -> list[GapCandidate]:
    """Agrupa las entidades por nombre (sin importar el tipo) y ordena por menciones
    en notas modificadas en la ventana reciente, luego por total."""
    notes = list(notes)
    by_id = {note.doc_id: note for note in notes}
    taken = own_note_keys(notes)
    cutoff = now - RECENT_WINDOW

    groups: dict[str, list[dict[str, Any]]] = {}
    for entity in entities:
        groups.setdefault(entity["canonical_name"], []).append(entity)

    candidates: list[GapCandidate] = []
    for key, group in groups.items():
        names = {key} | {canonicalize(a) for e in group for a in (e.get("aliases") or [])}
        if len(key) < 2 or key in GENERIC_TERMS or names & taken:
            continue
        mentions: set[UUID] = set()
        for entity in group:
            for source in entity.get("sources") or []:
                note = by_id.get(UUID(str(source)))
                if note is None or note.doc_type == "template":
                    continue
                if note.note_kind in _UNCOUNTED_NOTE_KINDS:
                    continue
                mentions.add(note.doc_id)
        if len(mentions) < min_notes:
            continue

        def modified(doc_id: UUID) -> float:
            value = by_id[doc_id].modified_at
            return value.timestamp() if value else 0.0

        ordered = sorted(mentions, key=lambda d: (-modified(d), str(d)))
        # El nombre visible es el de la variante con más fuentes.
        main = max(group, key=lambda e: (len(e.get("sources") or []), str(e.get("name"))))
        candidates.append(
            GapCandidate(
                key=key,
                name=main.get("name") or key,
                node_ids=sorted(str(e["node_id"]) for e in group),
                doc_ids=ordered,
                total=len(mentions),
                recent=sum(1 for d in mentions if modified(d) >= cutoff.timestamp()),
            )
        )
    return sorted(candidates, key=lambda c: (-c.recent, -c.total, c.key))


def quote_around(text: str, terms: Iterable[str], *, width: int = 200) -> str | None:
    """Cita breve alrededor de la primera mención de cualquiera de `terms`, o None.
    Palabra completa (admite plural): `git` no se cita con un texto sobre GitHub."""
    for term in terms:
        if not term:
            continue
        match = re.search(rf"(?<!\w){re.escape(term)}(?:e?s)?(?!\w)", text, re.IGNORECASE)
        if match is None:
            continue
        start = max(0, match.start() - width // 2)
        return " ".join(text[start : start + width].split())
    return None
