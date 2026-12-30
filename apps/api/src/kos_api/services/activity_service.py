"""Preguntas sobre la actividad propia (doc 18 §4.4), resueltas por reglas.

No pasan por el Planner: en la prueba del 2026-12-30 `llama3.2` no respondió ninguna de 5
preguntas de actividad (elegía mal el agente o inventaba el periodo). Sin LLM la respuesta
es exacta, y ningún dato de actividad llega a un modelo ni a la memoria.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

from sqlalchemy.ext.asyncio import AsyncEngine

from kos_core.activity import activity_day, render_period, resolve_period
from kos_core.schemas import EvidenceRef
from kos_core.storage import activity as activity_storage

_ASKS = re.compile(
    r"\bque (?:he hecho|hice|estuve haciendo)\b"
    r"|\ben que(?: \w+)? (?:he trabajado|trabaje|estuve)\b"
    r"|\b(?:que|cuales|cuantos) (?:proyectos?|commits?) (?:trabaje|toque|hice|avance)\b"
    r"|\ba que hora (?:me )?(?:empece|comence|inicie|termine|acabe|levante|desperte"
    r"|prendi|encendi|apague)\b"
    r"|\bcuant[oa]s? (?:tiempo|rato|horas) (?:\w+ )?(?:estuve|trabaje|pase|use|he trabajado"
    r"|he estado|llevo)\b"
    r"|\b(?:resumen de|resume) (?:mi |el |la )?(?:dia|semana|actividad|hoy|ayer)\b"
    r"|\bmi actividad\b"
)
_ASKS_START = re.compile(r"\ba que hora\b")
_ASKS_WAKE = re.compile(r"\b(?:levante|desperte)\b")
_WEEKDAYS = ("lunes", "martes", "miercoles", "jueves", "viernes", "sabado", "domingo")
_MONTHS = (
    "enero", "febrero", "marzo", "abril", "mayo", "junio", "julio", "agosto",
    "septiembre", "octubre", "noviembre", "diciembre",
)  # fmt: skip
_DAY_MONTH = re.compile(rf"\b(\d{{1,2}}) de ({'|'.join(_MONTHS)})(?: (?:de|del) (\d{{4}}))?\b")


@dataclass(frozen=True)
class ActivityQuestion:
    first: date
    last: date
    asks_wake_time: bool = False


@dataclass(frozen=True)
class ActivityAnswer:
    answer: str
    evidence: list[EvidenceRef]


def _plain(text: str) -> str:
    decomposed = unicodedata.normalize("NFD", text.lower())
    return "".join(c for c in decomposed if unicodedata.category(c) != "Mn")


def _range(text: str, today: date) -> tuple[date, date] | None:
    if match := re.search(r"\b\d{4}-\d{2}-\d{2}\b", text):
        try:
            day = date.fromisoformat(match[0])
        except ValueError:
            return None
        return day, day
    if match := _DAY_MONTH.search(text):
        month = _MONTHS.index(match[2]) + 1
        try:
            day = date(int(match[3] or today.year), month, int(match[1]))
            # Sin año, "el 23 de diciembre" es el último que pasó.
            if not match[3] and day > today:
                day = day.replace(year=today.year - 1)
        except ValueError:
            return None
        return day, day
    if re.search(r"\b(?:semana pasada|ultima semana)\b", text):
        return resolve_period("last_week", today)
    if re.search(r"\b(?:esta|la) semana\b|\bmi semana\b", text):
        return resolve_period("this_week", today)
    if re.search(r"\bultimos (?:7|siete) dias\b", text):
        return resolve_period("last_7_days", today)
    if re.search(r"\b(?:anteayer|antier|antes de ayer)\b", text):
        return today - timedelta(days=2), today - timedelta(days=2)
    if re.search(r"\bayer\b", text):
        return resolve_period("yesterday", today)
    if re.search(r"\bhoy\b|\b(?:mi|el|del) dia\b", text):
        return today, today
    for index, name in enumerate(_WEEKDAYS):
        if re.search(rf"\b{name}\b", text):
            # "El lunes" es el último que pasó, nunca hoy.
            day = today - timedelta(days=(today.weekday() - index - 1) % 7 + 1)
            return day, day
    return None


def parse_question(query: str, today: date) -> ActivityQuestion | None:
    """None si no es una pregunta de actividad: sigue el camino normal."""
    text = _plain(query)
    if not _ASKS.search(text):
        return None
    period = _range(text, today)
    if period is None:
        # "¿A qué hora empecé?" se entiende como hoy; "¿qué hice con X?" no.
        if not _ASKS_START.search(text):
            return None
        period = (today, today)
    return ActivityQuestion(*period, asks_wake_time=bool(_ASKS_WAKE.search(text)))


def _evidence(source_id: str, title: str, quote: str) -> EvidenceRef:
    return EvidenceRef(
        source_id=source_id, title=title, quote=quote, connector="activity", score=1.0
    )


async def answer(
    engine: AsyncEngine, query: str, *, now: datetime | None = None
) -> ActivityAnswer | None:
    question = parse_question(query, activity_day(now or datetime.now(UTC)))
    if question is None:
        return None
    first, last = question.first, question.last
    days = await activity_storage.daily_activity(engine, first, last)
    active = [d for d in days if d.has_data]
    if not active:
        span = first.isoformat() if first == last else f"{first} al {last}"
        return ActivityAnswer(f"No tengo actividad registrada para {span}.", [])

    evidence = [_evidence(f"activity/{d.day}", f"Actividad del {d.day}", d.text) for d in active]
    if first != last:
        evidence.insert(
            0, _evidence(f"activity/{first}..{last}", "Total del periodo", render_period(days))
        )
    lines = [f"{ref.quote} [{index}]" for index, ref in enumerate(evidence, start=1)]
    if question.asks_wake_time:
        lines.insert(
            0,
            "No sé a qué hora te levantaste: solo veo cuándo se usó la computadora por "
            "primera vez.",
        )
    return ActivityAnswer("\n\n".join(lines), evidence)
