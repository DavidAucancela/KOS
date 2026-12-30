"""Commits propios de los repos locales (doc 18 §4.2)."""

from __future__ import annotations

import logging
import os
import re
import subprocess
from collections.abc import Iterable, Iterator
from datetime import datetime
from pathlib import Path

from kos_core.schemas.activity import ActivityEvent, make_event_id

logger = logging.getLogger(__name__)

_MAX_DEPTH = 4
_SKIP = {"node_modules", ".venv", "venv", "vendor", "dist", "build"}
_TIMEOUT_SECONDS = 30
_SEPARATOR = "\x1f"


def find_repos(root: Path) -> Iterator[Path]:
    """Repos bajo `root`. Un `.git` que es archivo es un worktree del mismo repo."""
    for current, directories, _files in os.walk(root):
        path = Path(current)
        if ".git" in directories:
            yield path
        depth = len(path.relative_to(root).parts)
        directories[:] = (
            []
            if depth >= _MAX_DEPTH
            else sorted(d for d in directories if d not in _SKIP and not d.startswith("."))
        )


def _git(repo: Path, *args: str) -> str:
    result = subprocess.run(
        ["git", "-C", str(repo), *args],
        capture_output=True,
        text=True,
        errors="replace",
        timeout=_TIMEOUT_SECONDS,
    )
    return result.stdout if result.returncode == 0 else ""


def _project(repo: Path) -> str:
    """Nombre del remoto: dos clones del mismo repo son un solo proyecto."""
    remote = _git(repo, "config", "--get", "remote.origin.url").strip()
    match = re.search(r"([^/:]+?)(?:\.git)?/?$", remote)
    return match[1] if match else repo.name


def _authors(repo: Path) -> list[str]:
    values = (_git(repo, "config", key).strip() for key in ("user.name", "user.email"))
    return [value for value in values if value]


def collect_commits(
    roots: Iterable[Path], *, since: datetime, authors: Iterable[str] = ()
) -> list[ActivityEvent]:
    """Commits de `authors` (o de la identidad de git de cada repo) desde `since`. Un
    repo que falla se registra y no detiene al resto."""
    wanted = list(authors)
    events: dict[str, ActivityEvent] = {}
    for root in roots:
        if not root.is_dir():
            logger.warning("carpeta de repos inexistente: %s", root)
            continue
        for repo in find_repos(root):
            try:
                names = wanted or _authors(repo)
                if not names:
                    continue
                project = _project(repo)
                # Sin `--all`: incluiría los stash. Los merges no son trabajo propio.
                output = _git(
                    repo, "log", "--branches", "--remotes", "--no-merges",
                    "--fixed-strings", "--regexp-ignore-case",
                    *(f"--author={name}" for name in names),
                    f"--since={since.isoformat()}",
                    f"--format=%aI{_SEPARATOR}%s",
                )  # fmt: skip
            except (OSError, subprocess.TimeoutExpired):
                logger.warning("no se pudieron leer los commits de un repo", exc_info=True)
                continue
            for line in output.splitlines():
                authored, separator, subject = line.partition(_SEPARATOR)
                if not separator:
                    continue
                # No es el hash: así un rebase o un segundo clon no lo duplican.
                key = f"commit:{project}:{authored}:{subject}"
                events[key] = ActivityEvent(
                    event_id=make_event_id("git", key),
                    source="git",
                    kind="commit",
                    started_at=datetime.fromisoformat(authored),
                    project=project,
                    title=subject,
                )
    return list(events.values())
