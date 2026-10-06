"""Variantes de nombre para la resolución de entidades (doc 16 §3.2b)."""

from kos_workers.pipeline.entity_variants import differs_only_in_digits, plural_variants


def test_plural_a_singular_y_viceversa() -> None:
    assert plural_variants("riesgos") == ["riesgo"]
    assert plural_variants("riesgo") == ["riesgos", "riesgoes"]
    assert "herramienta" in plural_variants("herramientas")
    assert "clase" in plural_variants("clases")


def test_palabras_cortas_y_versiones_no_generan_variantes() -> None:
    assert plural_variants("red") == []
    assert plural_variants("redes") == []
    assert plural_variants("angular5") == []
    assert plural_variants("") == []


def test_solo_numeros_distintos_no_es_la_misma_entidad() -> None:
    assert differs_only_in_digits("angular5", "angular6")
    assert differs_only_in_digits("angular", "angular5")
    assert not differs_only_in_digits("angular", "angular")
    assert not differs_only_in_digits("react", "reactnative")
