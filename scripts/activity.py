"""Actividad diaria desde la terminal (doc 18).

uv run python scripts/activity.py import            # trae pantalla y commits
uv run python scripts/activity.py show [--days 7]   # resumen por día
uv run python scripts/activity.py forget 2026-01-05 [2026-01-07]
"""

from __future__ import annotations

import argparse
import asyncio
from datetime import UTC, date, datetime, timedelta

from kos_core.activity import activity_day, day_bounds
from kos_core.config import get_settings
from kos_core.storage.activity import daily_activity, delete_events
from kos_core.storage.postgres import create_engine
from kos_workers.tasks.activity import activity_dir, import_activity


async def _show(days: int) -> None:
    engine = create_engine(get_settings())
    today = activity_day(datetime.now(UTC))
    try:
        for daily in await daily_activity(engine, today - timedelta(days=days - 1), today):
            print(daily.text)
    finally:
        await engine.dispose()


async def _forget(first: date, last: date) -> None:
    """Borra el rango y evita que se vuelva a importar o capturar."""
    settings = get_settings()
    start, end = day_bounds(first)[0], day_bounds(last)[1]
    low, high = (f"{moment:%Y-%m-%d %H:%M:%S}" for moment in (start, end))
    directory = activity_dir(settings)
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    with (directory / "excluded.txt").open("a", encoding="utf-8") as handle:
        handle.write(f"{low}|{high}\n")
    log = directory / "pmset.log"
    if log.is_file():
        lines = log.read_text(encoding="utf-8").splitlines()
        kept = [line for line in lines if not low <= line[:19] < high]
        log.write_text("\n".join(kept) + "\n", encoding="utf-8")
    engine = create_engine(settings)
    try:
        print(f"{await delete_events(engine, start=start, end=end)} eventos borrados")
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("import")
    show = commands.add_parser("show")
    show.add_argument("--days", type=int, default=7)
    forget = commands.add_parser("forget")
    forget.add_argument("first", type=date.fromisoformat)
    forget.add_argument("last", type=date.fromisoformat, nargs="?")
    args = parser.parse_args()
    if args.command == "import":
        print(import_activity())
    elif args.command == "show":
        asyncio.run(_show(args.days))
    else:
        asyncio.run(_forget(args.first, args.last or args.first))
