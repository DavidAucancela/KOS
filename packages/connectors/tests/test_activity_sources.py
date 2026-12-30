"""Pantalla de macOS y commits propios (doc 18 §4.2)."""

from __future__ import annotations

import subprocess
from datetime import UTC, datetime
from pathlib import Path

from kos_connectors.activity import collect_commits, parse_screen_log

ON = "Notification        \tDisplay is turned on"
OFF = "Notification        \tDisplay is turned off"


def _log(*lines: tuple[str, str]) -> str:
    return "\n".join(f"2026-03-{stamp} -0500 {message}" for stamp, message in lines)


def test_un_tramo_por_encendido_y_apagado() -> None:
    [event] = parse_screen_log(_log(("10 08:30:00", ON), ("10 12:00:00", OFF)))
    assert event.started_at.isoformat() == "2026-03-10T08:30:00-05:00"
    assert event.ended_at is not None and event.ended_at.hour == 12
    assert not event.estimated


def test_los_despertares_automaticos_no_cuentan() -> None:
    text = _log(
        ("10 01:00:00", "DarkWake            \tDarkWake from Deep Idle"),
        ("10 01:00:20", "Sleep               \tEntering Sleep state due to 'Maintenance Sleep'"),
    )
    assert parse_screen_log(text) == []


def test_bateria_agotada_se_cierra_en_la_ultima_senal() -> None:
    text = _log(
        ("10 22:00:00", ON),
        ("11 01:15:00", "Assertions          \tPID 1 Released"),
        ("12 08:44:00", "Start               \tpowerd process is started"),
        ("12 08:44:01", ON),
        ("12 09:44:01", OFF),
    )
    first, second = parse_screen_log(text)
    assert first.ended_at is not None and first.ended_at.isoformat() == "2026-03-11T01:15:00-05:00"
    assert first.estimated
    assert not second.estimated


def test_un_tramo_abierto_conserva_su_id_al_cerrarse() -> None:
    opened = _log(("10 08:30:00", ON), ("10 09:00:00", "Assertions          \tPID 1"))
    [partial] = parse_screen_log(opened)
    [final] = parse_screen_log(opened + "\n" + _log(("10 10:00:00", OFF)))
    assert partial.estimated and not final.estimated
    assert partial.event_id == final.event_id


def test_lineas_ajenas_o_en_desorden_no_rompen() -> None:
    text = "UUID: x\n" + _log(("10 12:00:00", OFF), ("10 08:30:00", ON)) + "\n   id=1 level=255"
    assert len(parse_screen_log(text)) == 1


def _run(repo: Path, *args: str) -> None:
    identity = ["-c", "user.name=Ada", "-c", "user.email=ada@example.com"]
    subprocess.run(["git", "-C", str(repo), *identity, *args], check=True, capture_output=True)


def _repo(path: Path, *subjects: str) -> Path:
    path.mkdir(parents=True)
    _run(path, "init", "-q")
    for subject in subjects:
        _run(path, "commit", "-q", "--allow-empty", "-m", subject)
    return path


SINCE = datetime(2020, 1, 1, tzinfo=UTC)


def test_dos_clones_no_duplican_commits(tmp_path: Path) -> None:
    origin = _repo(tmp_path / "work" / "atlas", "uno", "dos")
    _run(origin, "remote", "add", "origin", "git@example.com:ada/atlas.git")
    clone = tmp_path / "work" / "nested" / "atlas-copia"
    subprocess.run(["git", "clone", "-q", str(origin), str(clone)], check=True)
    _run(clone, "remote", "set-url", "origin", "https://example.com/ada/atlas.git")

    events = collect_commits([tmp_path / "work"], since=SINCE, authors=["ada@example.com"])
    assert sorted(e.title or "" for e in events) == ["dos", "uno"]
    assert {e.project for e in events} == {"atlas"}


def test_solo_commits_propios_y_sin_stash(tmp_path: Path) -> None:
    repo = _repo(tmp_path / "boreal", "mio")
    (repo / "a.txt").write_text("x")
    _run(repo, "add", "a.txt")
    _run(repo, "stash")
    other = ["-c", "user.name=Bob", "-c", "user.email=bob@example.com"]
    subprocess.run(
        ["git", "-C", str(repo), *other, "commit", "-q", "--allow-empty", "-m", "ajeno"],
        check=True,
    )
    events = collect_commits([tmp_path], since=SINCE, authors=["Ada"])
    assert [e.title for e in events] == ["mio"]
    assert events[0].project == "boreal"


def test_carpeta_inexistente_no_falla(tmp_path: Path) -> None:
    assert collect_commits([tmp_path / "nada"], since=SINCE) == []
