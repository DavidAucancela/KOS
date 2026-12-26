"""Texto normalizado solo para el extractor (doc 16 §3.2c)."""

from kos_workers.pipeline.extraction_text import normalize_for_extraction
from kos_workers.pipeline.note_kind import APUNTE, TRANSCRIPCION


def test_mayusculas_de_enfasis_pasan_a_minusculas() -> None:
    texto = "se debe PRIMERO realizar el proceso para IDENTIFICAR PATRONES"
    assert normalize_for_extraction(texto, kind=APUNTE) == (
        "se debe primero realizar el proceso para identificar patrones"
    )


def test_siglas_cortas_se_conservan() -> None:
    texto = "Revisar OWASP, AWS y SQL. NOTA: usar HTTPS."
    assert normalize_for_extraction(texto, kind=APUNTE) == (
        "Revisar OWASP, AWS y SQL. nota: usar HTTPS."
    )


def test_espacios_y_lineas_en_blanco() -> None:
    texto = "  uno    dos\t\ttres  \n\n\n\ncuatro  "
    assert normalize_for_extraction(texto, kind=APUNTE) == "uno dos tres\n\ncuatro"


def test_muletillas_solo_en_transcripciones() -> None:
    texto = "Eh, mira aquí, mmm, la unidad ajá cambió"
    assert normalize_for_extraction(texto, kind=TRANSCRIPCION) == "mira aquí, la unidad cambió"
    assert normalize_for_extraction(texto, kind=APUNTE) == texto
