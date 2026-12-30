"""Reglas del resumen diario (doc 18 §4.3)."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta, timezone

from kos_core.activity import (
    activity_day,
    day_bounds,
    render_period,
    resolve_period,
    summarize_day,
)
from kos_core.schemas.activity import ActivityEvent, make_event_id

TZ = timezone(timedelta(hours=-5))
DAY = date(2026, 3, 10)  # martes


def _at(hour: int, minute: int = 0, *, day: int = 10) -> datetime:
    return datetime(2026, 3, day, hour, minute, tzinfo=TZ)


def _screen(start: datetime, end: datetime, *, estimated: bool = False) -> ActivityEvent:
    return ActivityEvent(
        event_id=make_event_id("macos", start.isoformat()),
        source="macos",
        kind="screen",
        started_at=start,
        ended_at=end,
        estimated=estimated,
    )


def _commit(moment: datetime, project: str) -> ActivityEvent:
    return ActivityEvent(
        event_id=make_event_id("git", f"{project}{moment}"),
        source="git",
        kind="commit",
        started_at=moment,
        project=project,
        title="cambio",
    )


def test_resumen_de_un_dia() -> None:
    events = [
        _screen(_at(8, 30), _at(12)),
        _screen(_at(14), _at(20, 10)),
        _commit(_at(9), "atlas"),
        _commit(_at(10), "atlas"),
        _commit(_at(11), "boreal"),
    ]
    daily = summarize_day(DAY, events, TZ)
    assert daily.first_activity == _at(8, 30)
    assert daily.last_activity == _at(20, 10)
    assert daily.screen_seconds == (3 * 60 + 30 + 6 * 60 + 10) * 60
    assert daily.text == (
        "Martes 2026-03-10. Primer uso de la computadora: 08:30. Último: 20:10. "
        "Pantalla encendida: 9 h 40 min. "
        "Proyectos: atlas (2 commits), boreal (1 commit)."
    )


def test_la_madrugada_cuenta_en_el_dia_anterior() -> None:
    late = _commit(_at(2, day=11), "atlas")
    assert summarize_day(DAY, [late], TZ).projects[0].commits == 1
    assert not summarize_day(date(2026, 3, 11), [late], TZ).has_data
    assert activity_day(_at(3, 59, day=11), TZ) == DAY
    assert activity_day(_at(4, day=11), TZ) == date(2026, 3, 11)


def test_un_tramo_que_cruza_las_cuatro_se_reparte_y_no_es_el_inicio_del_dia() -> None:
    events = [_screen(_at(2, day=11), _at(5, day=11)), _screen(_at(9, day=11), _at(10, day=11))]
    before = summarize_day(DAY, events, TZ)
    after = summarize_day(date(2026, 3, 11), events, TZ)
    assert before.screen_seconds == after.screen_seconds == 2 * 3600
    assert after.first_activity == _at(9, day=11)
    assert "Siguió encendida pasadas las 04:00 del día siguiente" in before.text


def test_un_dia_que_solo_arrastra_la_noche_anterior() -> None:
    night = _screen(_at(2, day=11), _at(4, 44, day=11), estimated=True)
    text = summarize_day(date(2026, 3, 11), [night], TZ).text
    assert "No se encendió: siguió desde la noche anterior hasta las 04:44" in text
    assert "44 min (aproximado)" in text
    assert "(aproximado)" in summarize_day(DAY, [night], TZ).text


def test_un_fin_deducido_se_avisa() -> None:
    daily = summarize_day(DAY, [_screen(_at(9), _at(11), estimated=True)], TZ)
    assert "2 h 0 min (aproximado)" in daily.text


def test_dia_sin_datos() -> None:
    assert summarize_day(DAY, [], TZ).text == "Martes 2026-03-10. Sin actividad registrada."


def test_sin_pantalla_se_habla_de_commits() -> None:
    text = summarize_day(DAY, [_commit(_at(9), "atlas")], TZ).text
    assert "Primer commit: 09:00" in text
    assert "Pantalla" not in text


def test_periodos() -> None:
    assert resolve_period("today", DAY) == (DAY, DAY)
    assert resolve_period("yesterday", DAY) == (date(2026, 3, 9), date(2026, 3, 9))
    assert resolve_period("this_week", DAY) == (date(2026, 3, 9), DAY)
    assert resolve_period("last_week", DAY) == (date(2026, 3, 2), date(2026, 3, 8))
    assert resolve_period("last_7_days", DAY) == (date(2026, 3, 4), DAY)


def test_total_del_periodo_suma_por_proyecto() -> None:
    events = [
        _screen(_at(9), _at(10)),
        _screen(_at(9, day=11), _at(11, day=11)),
        _commit(_at(9), "atlas"),
        _commit(_at(9, day=11), "atlas"),
    ]
    days = [summarize_day(date(2026, 3, d), events, TZ) for d in (10, 11, 12)]
    text = render_period(days)
    assert "2 de 3 días con actividad" in text
    assert "3 h 0 min" in text
    assert "Sin registro de pantalla" not in text
    without_screen = summarize_day(date(2026, 3, 12), [_commit(_at(9, day=12), "atlas")], TZ)
    assert "Sin registro de pantalla en 1 de esos días" in render_period([*days, without_screen])
    assert "atlas (2 commits)" in text


def test_los_limites_del_dia_en_utc() -> None:
    assert day_bounds(DAY, TZ)[0].astimezone(UTC) == datetime(2026, 3, 10, 9, tzinfo=UTC)
