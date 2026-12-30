"""Aislamiento de las pruebas unitarias: nunca tocan la infraestructura real.

`Settings` lee el `.env` del desarrollador, así que una prueba que arranca la API
completa (`TestClient(create_app())`) escribía en su base de datos: entre agosto y
diciembre de 2026 dejó 656 preguntas falsas en `messages`. Aquí se apuntan todos los
servicios a un puerto cerrado (como en CI, donde no hay infraestructura) y se vacían
las credenciales. Las marcadas `integration` sí usan la infraestructura local.
"""

from __future__ import annotations

from collections.abc import Iterator

import pytest

from kos_core.config import get_settings

_CLOSED = "127.0.0.1:1"

ISOLATED_ENV = {
    "DATABASE_URL": "",
    "POSTGRES_HOST": "127.0.0.1",
    "POSTGRES_PORT": "1",
    "NEO4J_URI": f"bolt://{_CLOSED}",
    "REDIS_URL": f"redis://{_CLOSED}/0",
    "MINIO_ENDPOINT": _CLOSED,
    "OLLAMA_BASE_URL": f"http://{_CLOSED}",
    "KOS_PLANNER_LLM_PROVIDER": "ollama",
    "KOS_WRITING_LLM_PROVIDER": "ollama",
    "KOS_LLM_PROVIDER_CHAIN": "",
    "KOS_EMBEDDING_PROVIDER": "ollama",
    "OPENAI_API_KEY": "",
    "OPENROUTER_API_KEY": "",
    "GROQ_API_KEY": "",
    "KOS_EMBEDDING_API_KEY": "",
    "LLM_OBSERVATORY_URL": "",
    "LLM_OBSERVATORY_TOKEN": "",
    "GITHUB_TOKEN": "",
    "BRAVE_SEARCH_API_KEY": "",
    "RAILWAY_API_TOKEN": "",
    "VAULT_REPO_URL": "",
    "KOS_GUARDIAN_ENABLED": "false",
}


@pytest.fixture(autouse=True)
def _isolate_from_real_services(
    request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch
) -> Iterator[None]:
    if request.node.get_closest_marker("integration") is not None:
        yield
        return
    for name, value in ISOLATED_ENV.items():
        monkeypatch.setenv(name, value)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()
