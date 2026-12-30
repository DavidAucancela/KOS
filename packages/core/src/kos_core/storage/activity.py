"""Tabla `activity_events` (doc 18 §4.1). No se copia al despliegue gestionado."""

from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, timedelta, tzinfo

from sqlalchemy import Boolean, Column, DateTime, Table, Text, and_, delete, func, or_, select
from sqlalchemy.dialects.postgresql import UUID, insert
from sqlalchemy.ext.asyncio import AsyncEngine

from kos_core.activity import day_bounds, summarize_day
from kos_core.schemas.activity import ActivityEvent, DailyActivity
from kos_core.storage.postgres import metadata

activity_events_table = Table(
    "activity_events",
    metadata,
    Column("event_id", UUID(as_uuid=True), primary_key=True),
    Column("source", Text, nullable=False),
    Column("kind", Text, nullable=False),
    Column("started_at", DateTime(timezone=True), nullable=False),
    Column("ended_at", DateTime(timezone=True)),
    Column("project", Text),
    Column("title", Text),
    Column("estimated", Boolean, nullable=False),
)

_BATCH = 500


async def upsert_events(engine: AsyncEngine, events: Sequence[ActivityEvent]) -> int:
    """Idempotente. Un tramo que estaba abierto se actualiza con su fin real."""
    unique = list({event.event_id: event for event in events}.values())
    async with engine.begin() as conn:
        for index in range(0, len(unique), _BATCH):
            statement = insert(activity_events_table).values(
                [event.model_dump() for event in unique[index : index + _BATCH]]
            )
            await conn.execute(
                statement.on_conflict_do_update(
                    index_elements=["event_id"],
                    set_={
                        name: statement.excluded[name]
                        for name in ("ended_at", "project", "title", "estimated")
                    },
                )
            )
    return len(unique)


async def list_events(
    engine: AsyncEngine, *, start: datetime, end: datetime
) -> list[ActivityEvent]:
    """Eventos que tocan `[start, end)`, incluido un tramo que empezó antes."""
    table = activity_events_table
    query = (
        select(table)
        .where(
            table.c.started_at < end,
            or_(table.c.started_at >= start, table.c.ended_at > start),
        )
        .order_by(table.c.started_at)
    )
    async with engine.connect() as conn:
        rows = (await conn.execute(query)).mappings().all()
    return [ActivityEvent.model_validate(dict(row)) for row in rows]


async def daily_activity(
    engine: AsyncEngine, first: date, last: date, tz: tzinfo | None = None
) -> list[DailyActivity]:
    """Un resumen por día, de `first` a `last` incluidos."""
    start, end = day_bounds(first, tz)[0], day_bounds(last, tz)[1]
    events = await list_events(engine, start=start, end=end)
    days = (last - first).days + 1
    return [summarize_day(first + timedelta(days=i), events, tz) for i in range(days)]


async def delete_events(engine: AsyncEngine, *, start: datetime, end: datetime) -> int:
    table = activity_events_table
    condition = and_(table.c.started_at >= start, table.c.started_at < end)
    async with engine.begin() as conn:
        count = (
            await conn.execute(select(func.count()).select_from(table).where(condition))
        ).scalar_one()
        await conn.execute(delete(table).where(condition))
    return int(count)
