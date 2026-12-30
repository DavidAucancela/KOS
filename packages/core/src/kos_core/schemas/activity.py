"""Actividad diaria (doc 18): eventos con hora, aparte de los documentos."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Literal

from pydantic import BaseModel, Field

# Espacio de nombres fijo: recapturar el mismo evento da el mismo id.
_ACTIVITY_NAMESPACE = uuid.UUID("b1d3a9f0-5c1e-4a55-9a43-7f1f0d1c8e18")

ActivitySource = Literal["git", "macos"]
ActivityKind = Literal["commit", "screen"]


def make_event_id(source: str, external_id: str) -> uuid.UUID:
    return uuid.uuid5(_ACTIVITY_NAMESPACE, f"{source}:{external_id}")


class ActivityEvent(BaseModel):
    event_id: uuid.UUID
    source: ActivitySource
    kind: ActivityKind
    started_at: datetime
    ended_at: datetime | None = None
    project: str | None = None
    title: str | None = None
    estimated: bool = False
    """El fin se dedujo (batería agotada, o tramo todavía abierto)."""


class ProjectActivity(BaseModel):
    project: str
    commits: int = Field(ge=0)


class DailyActivity(BaseModel):
    """Resumen de un día (de 04:00 a 04:00). Se calcula sin LLM."""

    day: date
    first_activity: datetime | None = None
    last_activity: datetime | None = None
    screen_seconds: int = Field(default=0, ge=0)
    estimated: bool = False
    projects: list[ProjectActivity] = Field(default_factory=list)
    text: str = ""

    @property
    def has_data(self) -> bool:
        return self.screen_seconds > 0 or bool(self.projects)
