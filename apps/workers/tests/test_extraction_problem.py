"""Registro de fallos de extracción: distinguir "no había nada" de "falló"."""

from __future__ import annotations

import pytest

from kos_workers.pipeline._json_utils import extraction_problem


@pytest.mark.parametrize(
    ("raw", "valid", "expected"),
    [
        ("[]", 0, None),
        ('[{"name": "x"}]', 1, None),
        ('[{"name": "Dja', 0, "respuesta_no_es_json"),
        ("No puedo leer el documento.", 0, "respuesta_no_es_json"),
        ('{"name": "x"}', 0, "respuesta_no_es_lista"),
        ('[{"name": "x", "type": "Package"}]', 0, "elementos_invalidos"),
    ],
)
def test_extraction_problem(raw: str, valid: int, expected: str | None) -> None:
    assert extraction_problem(raw, valid_items=valid) == expected
