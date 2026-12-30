"""GET /v1/activity/daily y que el chat no memorice actividad (doc 18)."""

from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

import pytest
from fastapi.testclient import TestClient

from kos_api.main import create_app
from kos_api.services import activity_service, memory_service
from kos_core.activity import day_bounds, summarize_day
from kos_core.config import get_settings
from kos_core.schemas.activity import ActivityEvent, DailyActivity, make_event_id
from kos_core.storage import activity as activity_storage


def test_resumen_con_sus_eventos(monkeypatch: pytest.MonkeyPatch) -> None:
    day = datetime(2026, 3, 10).date()
    start = day_bounds(day)[0] + timedelta(hours=5)
    event = ActivityEvent(
        event_id=make_event_id("macos", "x"),
        source="macos",
        kind="screen",
        started_at=start,
        ended_at=start + timedelta(hours=1),
    )

    async def fake_list(engine: Any, *, start: datetime, end: datetime) -> list[ActivityEvent]:
        return [event]

    monkeypatch.setattr(activity_storage, "list_events", fake_list)
    with TestClient(create_app()) as client:
        body = client.get("/v1/activity/daily", params={"date": "2026-03-10"}).json()
    assert body["screen_seconds"] == 3600
    assert "Primer uso de la computadora: 09:00" in body["text"]
    assert body["events"][0]["event_id"] == str(event.event_id)


TODAY = date(2026, 3, 10)  # martes


@pytest.mark.parametrize(
    ("query", "first", "last"),
    [
        ("¿A qué hora empecé hoy?", TODAY, TODAY),
        ("a que hora empece", TODAY, TODAY),
        ("¿qué hice ayer?", date(2026, 3, 9), date(2026, 3, 9)),
        ("¿en qué trabajé esta semana?", date(2026, 3, 9), TODAY),
        ("¿en qué proyectos trabajé el 2026-03-02?", date(2026, 3, 2), date(2026, 3, 2)),
        ("¿qué hice el 23 de diciembre?", date(2025, 12, 23), date(2025, 12, 23)),
        ("¿qué hice el lunes?", date(2026, 3, 9), date(2026, 3, 9)),
        ("¿qué hice el martes?", date(2026, 3, 3), date(2026, 3, 3)),
        (
            "¿cuánto tiempo estuve en la computadora la semana pasada?",
            date(2026, 3, 2),
            date(2026, 3, 8),
        ),
        ("¿cuántas horas trabajé hoy?", TODAY, TODAY),
        ("resumen de mi día", TODAY, TODAY),
    ],
)
def test_reconoce_preguntas_de_actividad(query: str, first: date, last: date) -> None:
    question = activity_service.parse_question(query, TODAY)
    assert question is not None
    assert (question.first, question.last) == (first, last)


@pytest.mark.parametrize(
    "query",
    [
        "¿qué es Docker?",
        "¿cuánto tiempo tarda un build de Docker?",
        "¿qué hice con Docker en el proyecto Atlas?",
        "¿qué decidimos la semana pasada sobre el despliegue?",
        "¿qué hice el 31 de febrero?",
        "resumen de Kubernetes",
        "hoy",
    ],
)
def test_lo_demas_sigue_el_camino_normal(query: str) -> None:
    assert activity_service.parse_question(query, TODAY) is None


def test_el_chat_responde_con_evidencia_y_sin_memorizar(monkeypatch: pytest.MonkeyPatch) -> None:
    learned: list[Any] = []
    monkeypatch.setattr(memory_service, "enqueue_learn", lambda *a, **kw: learned.append(kw))

    async def fake_daily(engine: Any, first: date, last: date) -> list[DailyActivity]:
        start = day_bounds(first)[0]
        event = ActivityEvent(
            event_id=make_event_id("macos", "x"),
            source="macos",
            kind="screen",
            started_at=start + timedelta(hours=5),
            ended_at=start + timedelta(hours=6),
        )
        return [summarize_day(first, [event])]

    monkeypatch.setattr(activity_storage, "daily_activity", fake_daily)
    monkeypatch.setenv("KOS_ACTIVITY_ENABLED", "true")
    get_settings.cache_clear()
    with TestClient(create_app()) as client:
        body = client.post("/v1/query", json={"query": "¿a qué hora me levanté hoy?"}).json()
    get_settings.cache_clear()
    assert body["answer"].startswith("No sé a qué hora te levantaste")
    assert "Primer uso de la computadora: 09:00" in body["answer"]
    assert body["evidence"][0]["connector"] == "activity"
    assert body["evidence"][0]["cloud_safe"] is False
    assert learned == []
