"""Señal de lagunas (doc 16 §3.3): funciones puras, sin infraestructura."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from kos_core.gaps import NoteInfo, is_listing, quote_around, rank_gaps

NOW = datetime(2026, 12, 23, tzinfo=UTC)


def _notes(n: int, *, days_old: int = 100, **extra: Any) -> list[NoteInfo]:
    return [
        NoteInfo(
            doc_id=uuid.uuid4(),
            title=f"Apunte {uuid.uuid4().hex[:6]}",
            source_id=f"carpeta/{uuid.uuid4().hex}.md",
            modified_at=NOW - timedelta(days=days_old),
            **extra,
        )
        for _ in range(n)
    ]


def _entity(name: str, notes: list[NoteInfo], node_id: str = "n1", **extra: Any) -> dict[str, Any]:
    return {
        "node_id": node_id,
        "canonical_name": name.lower(),
        "name": name,
        "aliases": [],
        "sources": [str(note.doc_id) for note in notes],
        **extra,
    }


def test_exige_un_minimo_de_notas_distintas() -> None:
    notes = _notes(3)
    assert rank_gaps([_entity("redis", notes)], notes, now=NOW) == []


def test_junta_las_menciones_de_un_nombre_con_varios_tipos() -> None:
    notes = _notes(4)
    entities = [_entity("Django", notes[:2], "a"), _entity("Django", notes[1:], "b")]
    [gap] = rank_gaps(entities, notes, now=NOW)
    assert gap.total == 4
    assert gap.node_ids == ["a", "b"]


def test_descarta_lo_que_ya_tiene_nota_por_archivo_o_titulo() -> None:
    notes = _notes(4)
    by_file = NoteInfo(doc_id=uuid.uuid4(), source_id="web/Django.md")
    by_title = NoteInfo(doc_id=uuid.uuid4(), title="Docker Compose", source_id="x/y.md")
    entities = [_entity("Django", notes), _entity("docker-compose", notes, "n2")]
    entities[1]["canonical_name"] = "dockercompose"
    assert rank_gaps(entities, [*notes, by_file, by_title], now=NOW) == []


def test_descarta_terminos_genericos_y_nombres_de_la_ontologia() -> None:
    notes = _notes(5)
    entities = [_entity(name, notes, name) for name in ("usuario", "sistema", "backend", "Task")]
    assert rank_gaps(entities, notes, now=NOW) == []


def test_indices_y_plantillas_no_cuentan_como_mencion() -> None:
    notes = [*_notes(3), *_notes(1, note_kind="indice"), *_notes(1, doc_type="template")]
    assert rank_gaps([_entity("redis", notes)], notes, now=NOW) == []


def test_gana_lo_que_crecio_recientemente() -> None:
    old = _notes(10)
    fresh = _notes(4, days_old=2)
    entities = [_entity("historico", old, "a"), _entity("reciente", fresh, "b")]
    ranked = rank_gaps(entities, [*old, *fresh], now=NOW)
    assert [gap.key for gap in ranked] == ["reciente", "historico"]
    assert ranked[0].recent == 4


def test_cita_alrededor_de_la_mencion_o_nada() -> None:
    assert quote_around("Hoy instalé Redis en local.", ["redis"]) == "Hoy instalé Redis en local."
    assert quote_around("nada que ver", ["redis"]) is None
    assert quote_around("Subido a GitHub", ["git"]) is None
    assert quote_around("Varios LLMs locales", ["llm"]) is not None


def test_con_enfoque_solo_salen_esos_temas_y_cuentan_nombre_y_ruta() -> None:
    notes = [
        *_notes(1),
        *(NoteInfo(doc_id=uuid.uuid4(), source_id=f"Work/Atlas/{i}.md") for i in range(3)),
    ]
    entities = [_entity("Atlas", notes[:1], "a"), _entity("Docker", notes, "b")]
    [gap] = rank_gaps(entities, notes, now=NOW, focus=["Atlas"])
    assert (gap.name, gap.total, gap.node_ids) == ("Atlas", 4, ["a"])


def test_con_enfoque_el_guion_no_impide_reconocer_la_nota_propia() -> None:
    notes = [*_notes(4), NoteInfo(doc_id=uuid.uuid4(), source_id="p/LLM-Observatory.md")]
    entities = [_entity("LLM Observatory", notes[:4])]
    assert rank_gaps(entities, notes, now=NOW, focus=["LLM Observatory"]) == []


def test_el_readme_o_indice_de_una_carpeta_es_su_nota_propia() -> None:
    for name in ("_README.md", "Index.md"):
        notes = [*_notes(4), NoteInfo(doc_id=uuid.uuid4(), source_id=f"Work/Atlas/{name}")]
        assert rank_gaps([_entity("Atlas", notes[:4])], notes, now=NOW) == []


def test_un_listado_de_temas_no_sirve_de_cita() -> None:
    topics = ["Atlas", "Boreal", "Ceres"]
    assert is_listing("proyecto/{atlas|boreal|ceres}", topics)
    assert not is_listing("Atlas usa la API de Boreal", topics)
