"""Reglas del resumen diario (doc 18 §4.3). Puro: ni base de datos ni LLM."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable
from datetime import date, datetime, time, timedelta, tzinfo
from typing import Literal

from kos_core.schemas.activity import ActivityEvent, DailyActivity, ProjectActivity

# El día va de 04:00 a 04:00: la madrugada cuenta en el día anterior.
DAY_START = time(4, 0)

Period = Literal["today", "yesterday", "this_week", "last_week", "last_7_days"]

_WEEKDAYS = ("lunes", "martes", "miércoles", "jueves", "viernes", "sábado", "domingo")


def _local(moment: datetime, tz: tzinfo | None) -> datetime:
    """A la zona pedida; sin `tz`, la del sistema (con su horario de verano)."""
    return moment.astimezone(tz)


def day_bounds(day: date, tz: tzinfo | None = None) -> tuple[datetime, datetime]:
    def at(value: date) -> datetime:
        naive = datetime.combine(value, DAY_START)
        return naive.replace(tzinfo=tz) if tz is not None else naive.astimezone()

    return at(day), at(day + timedelta(days=1))


def activity_day(moment: datetime, tz: tzinfo | None = None) -> date:
    """Día al que pertenece un instante."""
    local = _local(moment, tz)
    return local.date() if local.time() >= DAY_START else local.date() - timedelta(days=1)


def resolve_period(period: Period, today: date) -> tuple[date, date]:
    """Primer y último día (incluidos). La semana empieza el lunes."""
    monday = today - timedelta(days=today.weekday())
    if period == "yesterday":
        return today - timedelta(days=1), today - timedelta(days=1)
    if period == "this_week":
        return monday, today
    if period == "last_week":
        return monday - timedelta(days=7), monday - timedelta(days=1)
    if period == "last_7_days":
        return today - timedelta(days=6), today
    return today, today


def summarize_day(
    day: date, events: Iterable[ActivityEvent], tz: tzinfo | None = None
) -> DailyActivity:
    start, end = day_bounds(day, tz)
    commits: list[ActivityEvent] = []
    first_screen: datetime | None = None
    moments: list[datetime] = []
    seconds = 0.0
    estimated = False
    for event in events:
        if event.kind == "commit":
            if start <= event.started_at < end:
                commits.append(event)
                moments.append(event.started_at)
            continue
        if event.ended_at is None:
            continue
        # Un tramo que cruza las 04:00 se reparte entre los dos días.
        begin, finish = max(event.started_at, start), min(event.ended_at, end)
        if finish <= begin:
            continue
        seconds += (finish - begin).total_seconds()
        moments.append(finish)
        estimated = estimated or event.estimated
        if event.started_at >= start and (first_screen is None or begin < first_screen):
            first_screen = begin

    counts = Counter(event.project or "sin proyecto" for event in commits)
    daily = DailyActivity(
        day=day,
        # Sin registro de pantalla, el primer commit es lo único que se sabe.
        first_activity=first_screen or min((c.started_at for c in commits), default=None),
        last_activity=max(moments, default=None),
        screen_seconds=round(seconds),
        estimated=estimated,
        projects=[
            ProjectActivity(project=name, commits=count)
            for name, count in sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        ],
    )
    daily.text = render_day(daily, tz)
    return daily


def _duration(seconds: int) -> str:
    minutes = round(seconds / 60)
    hours, rest = divmod(minutes, 60)
    return f"{hours} h {rest} min" if hours else f"{rest} min"


def render_day(daily: DailyActivity, tz: tzinfo | None = None) -> str:
    """El resumen en una línea; toda cifra sale de `daily`."""
    head = f"{_WEEKDAYS[daily.day.weekday()].capitalize()} {daily.day.isoformat()}."
    if not daily.has_data:
        return f"{head} Sin actividad registrada."
    parts = [head]
    if daily.first_activity is not None:
        parts.append(
            f"Primer uso de la computadora: {_local(daily.first_activity, tz):%H:%M}."
            if daily.screen_seconds
            else f"Primer commit: {_local(daily.first_activity, tz):%H:%M}."
        )
    if daily.last_activity is not None:
        last = _local(daily.last_activity, tz)
        if daily.first_activity is None:
            parts.append(f"No se encendió: siguió desde la noche anterior hasta las {last:%H:%M}.")
        elif daily.last_activity >= day_bounds(daily.day, tz)[1]:
            parts.append("Siguió encendida pasadas las 04:00 del día siguiente.")
        else:
            next_day = " del día siguiente" if last.date() > daily.day else ""
            parts.append(f"Último: {last:%H:%M}{next_day}.")
    if daily.screen_seconds:
        note = " (aproximado)" if daily.estimated else ""
        parts.append(f"Pantalla encendida: {_duration(daily.screen_seconds)}{note}.")
    if daily.projects:
        listed = ", ".join(
            f"{p.project} ({p.commits} commit{'s' if p.commits != 1 else ''})"
            for p in daily.projects
        )
        parts.append(f"Proyectos: {listed}.")
    else:
        parts.append("Sin commits.")
    return " ".join(parts)


def render_period(days: list[DailyActivity]) -> str:
    """Totales de varios días, para que el LLM no tenga que sumar."""
    active = [d for d in days if d.has_data]
    seconds = sum(d.screen_seconds for d in active)
    counts: Counter[str] = Counter()
    for daily in active:
        counts.update({p.project: p.commits for p in daily.projects})
    parts = [
        f"Total del {days[0].day.isoformat()} al {days[-1].day.isoformat()}:",
        f"{len(active)} de {len(days)} días con actividad.",
    ]
    if seconds:
        note = " (aproximado)" if any(d.estimated for d in active) else ""
        parts.append(f"Pantalla encendida: {_duration(seconds)}{note}.")
    # Un día con commits y sin pantalla es un hueco del registro, no cero horas.
    if missing := sum(1 for d in active if not d.screen_seconds):
        parts.append(f"Sin registro de pantalla en {missing} de esos días.")
    if counts:
        ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
        listed = ", ".join(f"{n} ({c} commit{'s' if c != 1 else ''})" for n, c in ordered)
        parts.append(f"Proyectos: {listed}.")
    return " ".join(parts)
