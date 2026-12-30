"""Tramos de pantalla encendida a partir de `pmset -g log` (doc 18 §4.3).

El texto lo guarda cada hora `scripts/activity_capture.py`, porque macOS conserva
alrededor de una semana.
"""

from __future__ import annotations

import re
from datetime import datetime

from kos_core.schemas.activity import ActivityEvent, make_event_id

_LINE = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d [-+]\d{4}) (\S+)\s*(.*)$")


def parse_screen_log(text: str) -> list[ActivityEvent]:
    """Un evento por tramo. Los despertares automáticos no encienden la pantalla, así
    que no cuentan. Un tramo sin apagado se cierra en la última señal y queda
    `estimated`: antes del reinicio si se agotó la batería, o al final del registro si
    sigue abierto (la siguiente importación lo corrige)."""
    lines: list[tuple[datetime, str, str]] = []
    for raw in text.splitlines():
        match = _LINE.match(raw)
        if match is not None:
            moment = datetime.strptime(match[1], "%Y-%m-%d %H:%M:%S %z")
            lines.append((moment, match[2], match[3]))
    # La captura agrega líneas por lotes; el orden estable respeta las del mismo segundo.
    lines.sort(key=lambda line: line[0])

    events: list[ActivityEvent] = []
    opened: datetime | None = None
    last_seen: datetime | None = None

    def close(end: datetime, *, estimated: bool) -> None:
        nonlocal opened
        if opened is not None and end > opened:
            events.append(
                ActivityEvent(
                    event_id=make_event_id("macos", f"screen:{opened.isoformat()}"),
                    source="macos",
                    kind="screen",
                    started_at=opened,
                    ended_at=end,
                    estimated=estimated,
                )
            )
        opened = None

    for moment, domain, message in lines:
        if domain == "Start" and last_seen is not None:
            close(last_seen, estimated=True)
        elif domain == "Notification" and "Display is turned on" in message:
            opened = opened or moment
        elif (domain == "Notification" and "Display is turned off" in message) or (
            domain == "Sleep" and "Entering Sleep" in message
        ):
            close(moment, estimated=False)
        last_seen = moment
    if last_seen is not None:
        close(last_seen, estimated=True)
    return events
