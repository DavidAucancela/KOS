"""Variantes de nombre para la resolución de entidades (doc 16 §3.2b).

La medición del 2026-10-02 encontró 290 pares de entidades casi duplicadas sobre
4.550; lo más frecuente fue singular/plural (`riesgo`/`riesgos`,
`header`/`headers`). Esa diferencia se resuelve sin LLM: si existe un nodo del mismo
tipo con la otra forma, es la misma entidad. Las variantes de idioma o de orden
siguen pasando por el veredicto del LLM (doc 12 §3), y los nombres que solo difieren
en números (`angular5`/`angular6`) no se fusionan nunca.

Trabaja sobre `canonical_name` (sin acentos, minúsculas, sin espacios ni
puntuación, ver `kos_core.ontology.canonicalize`).
"""

from __future__ import annotations

import re

# Base mínima para proponer una variante: evita fusionar palabras cortas
# (`gas`/`ga`, `red`/`redes`) donde la regla del plural falla más.
MIN_BASE_LENGTH = 4

_DIGITS_RE = re.compile(r"\d")


def plural_variants(canonical: str) -> list[str]:
    """Otras formas (singular o plural) con las que buscar un nodo existente."""
    if not canonical or canonical[-1].isdigit():
        return []
    if canonical.endswith("es"):
        base, candidates = canonical[:-2], [canonical[:-2], canonical[:-1]]
    elif canonical.endswith("s"):
        base, candidates = canonical[:-1], [canonical[:-1]]
    else:
        base, candidates = canonical, [f"{canonical}s", f"{canonical}es"]
    if len(base) < MIN_BASE_LENGTH:
        return []
    return candidates


def differs_only_in_digits(canonical_a: str, canonical_b: str) -> bool:
    """`angular5` vs `angular6`, `angular` vs `angular5`: versiones distintas, no la
    misma entidad escrita de otra forma."""
    if canonical_a == canonical_b:
        return False
    return _DIGITS_RE.sub("", canonical_a) == _DIGITS_RE.sub("", canonical_b)
