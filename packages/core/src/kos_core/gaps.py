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

# Una nota así resume la carpeta que la contiene: es la nota propia de ese tema.
_FOLDER_INDEX_STEMS = frozenset({"readme", "index"})
# Un texto que nombra tantos temas de enfoque es un listado y no explica ninguno.
LISTING_TOPICS = 3

# Términos demasiado genéricos para proponer una nota. Ampliable.
_GENERIC_WORDS = (
    "IA", "inteligencia artificial", "seguridad", "usuario", "usuarios", "user", "users",
    "sistema", "sistemas",
    "backend", "frontend", "datos", "información", "proyecto", "tarea", "evento", "nota",
    "documento", "archivo", "código", "aplicación", "app", "servidor", "cliente", "API",
    "artículo", "tutorial", "ejemplo", "clase", "curso", "tema", "web", "software",
)  # fmt: skip
GENERIC_TERMS = frozenset(canonicalize(term) for term in (*_GENERIC_WORDS, *NODE_TYPES))


def _words(text: str) -> str:
    """Palabras normalizadas y rodeadas de espacios, para buscar un tema como frase."""
    words = (canonicalize(word) for word in re.split(r"[\W_]+", text))
    return f" {' '.join(word for word in words if word)} "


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
    """Nombres que ya tienen nota: título, nombre de archivo (sin carpeta) y la
    carpeta cuando la nota es su README o índice."""
    keys: set[str] = set()
    for note in notes:
        path = PurePosixPath(note.source_id)
        stem = canonicalize(path.stem)
        keys.add(stem)
        if stem in _FOLDER_INDEX_STEMS:
            keys.add(canonicalize(path.parent.name))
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
    focus: Iterable[str] = (),
) -> list[GapCandidate]:
    """Agrupa las entidades por nombre (sin importar el tipo) y ordena por menciones
    en notas modificadas en la ventana reciente, luego por total.

    Con `focus` (temas que el usuario quiere seguir, p. ej. sus proyectos) solo
    esos son candidatos, y además cuentan las notas que los llevan en el título
    o en la ruta."""
    notes = list(notes)
    by_id = {note.doc_id: note for note in notes}
    taken = own_note_keys(notes)
    wanted = {canonicalize(term): term.strip() for term in focus}
    wanted.pop("", None)
    cutoff = now - RECENT_WINDOW

    groups: dict[str, list[dict[str, Any]]] = {}
    for entity in entities:
        name = entity["canonical_name"]
        if wanted and name not in wanted:
            continue
        groups.setdefault(name, []).append(entity)

    candidates: list[GapCandidate] = []
    for key, group in groups.items():
        # En un tema de enfoque solo cuenta una nota con su nombre: el grafo guarda
        # subnotas ("Atlas - login") como alias y eso lo daría por explicado.
        aliases = [] if wanted else [a for e in group for a in (e.get("aliases") or [])]
        names = {key} | {canonicalize(a) for a in aliases}
        if len(key) < 2 or key in GENERIC_TERMS or names & taken:
            continue
        named: set[UUID] = set()  # llevan el tema en el nombre: se citan primero
        found = {UUID(str(s)) for e in group for s in (e.get("sources") or [])}
        if wanted:
            topic = _words(wanted[key])
            named = {n.doc_id for n in notes if topic in _words(f"{n.source_id} {n.title or ''}")}
            found |= named
        mentions = {
            doc_id
            for doc_id in found
            if (note := by_id.get(doc_id)) is not None
            and note.doc_type != "template"
            and note.note_kind not in _UNCOUNTED_NOTE_KINDS
        }
        if len(mentions) < min_notes:
            continue

        def modified(doc_id: UUID) -> float:
            value = by_id[doc_id].modified_at
            return value.timestamp() if value else 0.0

        ordered = sorted(mentions, key=lambda d: (d not in named, -modified(d), str(d)))
        # El nombre visible es el de la variante con más fuentes.
        main = max(group, key=lambda e: (len(e.get("sources") or []), str(e.get("name"))))
        candidates.append(
            GapCandidate(
                key=key,
                name=wanted.get(key) or main.get("name") or key,
                node_ids=sorted(str(e["node_id"]) for e in group),
                doc_ids=ordered,
                total=len(mentions),
                recent=sum(1 for d in mentions if modified(d) >= cutoff.timestamp()),
            )
        )
    return sorted(candidates, key=lambda c: (-c.recent, -c.total, c.key))


def is_listing(text: str, topics: Iterable[str]) -> bool:
    """True si el texto nombra `LISTING_TOPICS` o más temas de enfoque."""
    named = {canonicalize(t) for t in topics if quote_around(text, [t.strip()]) is not None}
    named.discard("")
    return len(named) >= LISTING_TOPICS


def quote_around(text: str, terms: Iterable[str], *, width: int = 200) -> str | None:
    """Cita breve alrededor de la primera mención de cualquiera de `terms`, o None.
    Palabra completa (admite plural): `git` no se cita con un texto sobre GitHub."""
    for term in terms:
        if not term:
            continue
        # `Mi-proyecto` también cita "Mi Proyecto".
        phrase = r"[\s_-]+".join(re.escape(part) for part in re.split(r"[\s_-]+", term))
        match = re.search(rf"(?<!\w){phrase}(?:e?s)?(?!\w)", text, re.IGNORECASE)
        if match is None:
            continue
        start = max(0, match.start() - width // 2)
        return " ".join(text[start : start + width].split())
    return None
