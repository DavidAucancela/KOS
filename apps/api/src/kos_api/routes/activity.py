"""GET /v1/activity/daily — resumen de un día (doc 18 §4.4)."""

from __future__ import annotations

from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncEngine

from kos_api.deps import postgres_engine
from kos_core.activity import activity_day, day_bounds, summarize_day
from kos_core.schemas.activity import ActivityEvent, DailyActivity
from kos_core.storage import activity as activity_storage

router = APIRouter(prefix="/v1/activity", tags=["activity"])


class DailyActivityResponse(DailyActivity):
    events: list[ActivityEvent]
    """La evidencia: de dónde sale cada cifra."""


@router.get("/daily", response_model=DailyActivityResponse)
async def daily(
    date: date | None = None, engine: AsyncEngine = Depends(postgres_engine)
) -> DailyActivityResponse:
    """Sin `date`, el día en curso (que empieza a las 04:00)."""
    day = date or activity_day(datetime.now(UTC))
    start, end = day_bounds(day)
    events = await activity_storage.list_events(engine, start=start, end=end)
    return DailyActivityResponse(**summarize_day(day, events).model_dump(), events=events)
