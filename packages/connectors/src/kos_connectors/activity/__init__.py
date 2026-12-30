"""Fuentes de actividad (doc 18). No implementan `Connector`: su sync retira lo que
deja de aparecer en la fuente, y el registro de macOS olvida a los pocos días."""

from kos_connectors.activity.git_commits import collect_commits
from kos_connectors.activity.macos_screen import parse_screen_log

__all__ = ["collect_commits", "parse_screen_log"]
