"""Las pruebas unitarias no pueden alcanzar la infraestructura real (conftest raíz)."""

from __future__ import annotations

from kos_core.config import get_settings


def test_los_servicios_apuntan_a_un_puerto_cerrado() -> None:
    settings = get_settings()
    assert "@127.0.0.1:1/" in settings.postgres_dsn
    for url in (
        settings.neo4j_uri,
        settings.redis_url,
        settings.minio_endpoint,
        settings.ollama_base_url,
    ):
        assert "127.0.0.1:1" in url


def test_no_hay_credenciales_de_servicios_externos() -> None:
    settings = get_settings()
    assert not settings.openai_api_key
    assert not settings.openrouter_api_key
    assert not settings.github_token
    assert not settings.railway_api_token
