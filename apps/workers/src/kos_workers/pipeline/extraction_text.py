"""Texto normalizado solo para el extractor (doc 16 §3.2c).

Muchas notas tienen formato irregular: espacios repetidos, palabras en mayúsculas
usadas como énfasis ("se debe PRIMERO realizar…") y, en las transcripciones,
muletillas. El LLM tomaba esas palabras como entidades. Esta limpieza se aplica
solo al texto que va en los prompts de s7/s8: los chunks guardados y la evidencia
(`evidence[]`) siguen citando el texto original.
"""

from __future__ import annotations

import re

from kos_workers.pipeline.note_kind import TRANSCRIPCION

# Palabras en mayúsculas de 6+ letras se pasan a minúsculas: las siglas técnicas
# (AWS, SQL, OWASP, HTTPS) son casi siempre más cortas. Las palabras cortas de
# énfasis frecuentes van en una lista explícita.
EMPHASIS_MIN_LENGTH = 6
_SHORT_EMPHASIS_WORDS = frozenset(
    {
        "ANTES",
        "AHORA",
        "AQUI",
        "AQUÍ",
        "CADA",
        "DEBE",
        "LUEGO",
        "NOTA",
        "NUNCA",
        "PASO",
        "SOLO",
        "TODO",
    }
)
_UPPER_WORD_RE = re.compile(r"\b[A-ZÁÉÍÓÚÜÑ]{4,}\b")
_HORIZONTAL_SPACE_RE = re.compile(r"[ \t]{2,}")
_BLANK_LINES_RE = re.compile(r"\n{3,}")
_TRANSCRIPT_FILLERS_RE = re.compile(r"\b(?:e+h+m*|e+m+|m{2,}|aj[aá])\b[,.]?\s*", re.IGNORECASE)


def _lower_emphasis(match: re.Match[str]) -> str:
    word = match.group(0)
    if len(word) >= EMPHASIS_MIN_LENGTH or word in _SHORT_EMPHASIS_WORDS:
        return word.lower()
    return word


def normalize_for_extraction(text: str, *, kind: str) -> str:
    """Versión del texto que ven los prompts de s7/s8 para una nota de tipo `kind`."""
    cleaned = _UPPER_WORD_RE.sub(_lower_emphasis, text)
    if kind == TRANSCRIPCION:
        cleaned = _TRANSCRIPT_FILLERS_RE.sub("", cleaned)
    cleaned = _HORIZONTAL_SPACE_RE.sub(" ", cleaned)
    cleaned = "\n".join(line.strip() for line in cleaned.splitlines())
    return _BLANK_LINES_RE.sub("\n\n", cleaned).strip()
