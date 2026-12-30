"""`kos.import_activity` (doc 18 §4.2): pantalla y commits → `activity_events`."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from kos_connectors.activity import collect_commits, parse_screen_log
from kos_core.config import Settings, get_settings
from kos_core.schemas.activity import ActivityEvent
from kos_core.storage.activity import upsert_events
from kos_core.storage.postgres import create_engine
from kos_workers.celery_app import app

# Reimportar es idempotente: basta con cubrir lo que KOS pudo pasar apagado.
COMMIT_WINDOW = timedelta(days=30)


def _split(value: str) -> list[str]:
    return [item.strip() for item in value.split(",") if item.strip()]


def activity_dir(settings: Settings) -> Path:
    return Path(settings.kos_activity_dir).expanduser()


def excluded_ranges(directory: Path) -> list[tuple[datetime, datetime]]:
    """Rangos olvidados a pedido del usuario: `inicio|fin` en hora local."""
    path = directory / "excluded.txt"
    if not path.is_file():
        return []
    ranges = []
    for line in path.read_text(encoding="utf-8").splitlines():
        start, separator, end = line.partition("|")
        if separator:
            ranges.append(
                (
                    datetime.fromisoformat(start).astimezone(),
                    datetime.fromisoformat(end).astimezone(),
                )
            )
    return ranges


def collect(settings: Settings, *, now: datetime | None = None) -> list[ActivityEvent]:
    directory = activity_dir(settings)
    events: list[ActivityEvent] = []
    log = directory / "pmset.log"
    if log.is_file():
        events += parse_screen_log(log.read_text(encoding="utf-8"))
    events += collect_commits(
        [Path(item).expanduser() for item in _split(settings.kos_activity_repos)],
        since=(now or datetime.now(UTC)) - COMMIT_WINDOW,
        authors=_split(settings.kos_activity_git_authors),
    )
    excluded = excluded_ranges(directory)
    return [
        event
        for event in events
        if not any(start <= event.started_at < end for start, end in excluded)
    ]


async def _import(settings: Settings) -> dict[str, Any]:
    events = collect(settings)
    engine = create_engine(settings)
    try:
        await upsert_events(engine, events)
    finally:
        await engine.dispose()
    return {
        "screen": sum(1 for e in events if e.kind == "screen"),
        "commits": sum(1 for e in events if e.kind == "commit"),
    }


@app.task(name="kos.import_activity")
def import_activity() -> dict[str, Any]:
    settings = get_settings()
    if not settings.kos_activity_enabled:
        return {"skipped": "KOS_ACTIVITY_ENABLED=false"}
    return asyncio.run(_import(settings))
