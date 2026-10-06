"""Reexporta `kos_core.json_utils` (promovido a core en Sprint 18: `Planner`
en `packages/agents` también lo necesita, no solo s7/s8 acá), más utilidades
de s7/s8 para limpiar lo que devuelve el LLM antes de validarlo."""

from __future__ import annotations

from typing import Any

from kos_core.json_utils import strip_code_fence

# Escala descrita en palabras en los prompts de s7/s8 (doc 16 §3.1): el ejemplo
# usa un valor intermedio para que el modelo no copie un extremo de la escala.
CONFIDENCE_SCALE_HINT = (
    '"confidence" es un número entre 0 y 1 que indica cuán explícito es el texto: '
    "cerca de 1 si se nombra literalmente y es central, cerca de 0.5 si se menciona "
    "de pasada."
)


# Tope de tokens de una respuesta de s7/s8 (doc 16 §3.8): sin tope, el modelo local
# a veces entra en bucle y genera miles de tokens hasta el timeout. Una lista de
# entidades o relaciones de un chunk cabe de sobra; una respuesta cortada no parsea
# y ese chunk queda sin extracción, que es mejor que bloquear la nota entera.
EXTRACTION_MAX_TOKENS = 1024


def drop_placeholder_confidence(item: dict[str, Any]) -> dict[str, Any]:
    """Un `confidence` exactamente 0 se trata como valor ausente (doc 16 §3.1).

    Los prompts anteriores mostraban `"confidence": 0.0-1.0` como plantilla y el
    modelo local copiaba el 0.0: no medía nada. Sin el campo, el esquema
    (`EntityCandidate`/`RelationCandidate`) aplica su default neutro."""
    confidence = item.get("confidence")
    if isinstance(confidence, int | float) and not isinstance(confidence, bool) and confidence == 0:
        return {key: value for key, value in item.items() if key != "confidence"}
    return item


__all__ = [
    "CONFIDENCE_SCALE_HINT",
    "EXTRACTION_MAX_TOKENS",
    "drop_placeholder_confidence",
    "strip_code_fence",
]
