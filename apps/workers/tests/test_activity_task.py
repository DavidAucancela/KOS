"""`kos.import_activity`, captura horaria y olvido (doc 18 §4.2 y §5)."""

from __future__ import annotations

import importlib.util
from datetime import datetime
from pathlib import Path
from types import ModuleType

import pytest

from kos_core.config import Settings
from kos_workers.tasks import activity as activity_task

LINES = [
    "2026-03-10 08:30:00 -0500 Notification        \tDisplay is turned on   ",
    "2026-03-10 08:31:00 -0500 Assertions          \tPID 1 Created",
    "2026-03-10 12:00:00 -0500 Notification        \tDisplay is turned off",
    "   id=684  level=255 sin fecha",
]


@pytest.fixture()
def capture() -> ModuleType:
    path = Path(__file__).parents[3] / "scripts" / "activity_capture.py"
    spec = importlib.util.spec_from_file_location("activity_capture", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _settings(directory: Path) -> Settings:
    return Settings(
        _env_file=None,
        kos_activity_enabled=True,
        kos_activity_dir=str(directory),
        kos_activity_repos="",
    )


def test_apagada_no_toca_nada(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(activity_task, "get_settings", lambda: Settings(_env_file=None))
    assert "skipped" in activity_task.import_activity()


def test_la_captura_guarda_solo_lo_necesario_y_no_repite(capture: ModuleType) -> None:
    kept = capture.relevant(LINES)
    assert [line[11:19] for line in kept] == ["08:30:00", "12:00:00", "12:00:00"]
    merged = capture.merge([], kept, [])
    assert len(merged) == 2
    assert capture.merge(merged, kept, []) == merged


def test_la_captura_conserva_la_ultima_senal_antes_de_un_reinicio(capture: ModuleType) -> None:
    start = "2026-03-11 09:00:00 -0500 Start               \tpowerd process is started"
    kept = capture.relevant([LINES[0], LINES[1], start])
    assert LINES[1] in kept


def test_un_rango_olvidado_no_vuelve(tmp_path: Path, capture: ModuleType) -> None:
    (tmp_path / "pmset.log").write_text("\n".join(LINES), encoding="utf-8")
    settings = _settings(tmp_path)
    now = datetime.fromisoformat("2026-03-11T00:00:00-05:00")
    assert len(activity_task.collect(settings, now=now)) == 1

    (tmp_path / "excluded.txt").write_text(
        "2026-03-09 04:00:00|2026-03-12 04:00:00\n", encoding="utf-8"
    )
    assert activity_task.collect(settings, now=now) == []
    ranges = capture.excluded_ranges(tmp_path)
    assert capture.merge([], capture.relevant(LINES), ranges) == []
