"""Un timeout del modelo local reintenta la extracción en vez de perder la nota."""

from __future__ import annotations

import httpx

from kos_workers.tasks.graph_sync import graph_sync


def test_reintenta_ante_fallos_de_conexion_o_timeout() -> None:
    assert issubclass(httpx.ReadTimeout, graph_sync.autoretry_for)
    assert graph_sync.max_retries == 4
