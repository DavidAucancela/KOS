"""Tipo de nota antes de extraer (doc 16 §3.2a)."""

from kos_workers.pipeline.note_kind import (
    APUNTE,
    CHECKLIST,
    COMANDOS,
    CUESTIONARIO,
    INDICE,
    TRANSCRIPCION,
    allows_entity,
    allows_relation,
    classify_note,
    extraction_policy,
)


def _classify(
    text: str, *, title: str = "Nota", links: int = 0, declared: str | None = None
) -> str:
    return classify_note(
        title=title, source_id=f"{title}.md", text=text, link_count=links, declared_kind=declared
    )


def test_apunte_por_defecto() -> None:
    texto = (
        "Los algoritmos de agrupación más comunes son K-medias y PCA. Sirven para explorar datos."
    )
    assert _classify(texto) == APUNTE


def test_tipo_declarado_por_la_fuente_manda() -> None:
    assert _classify("Hola.", declared="Transcripción") == TRANSCRIPCION
    assert _classify("Hola.", declared="MOC") == INDICE


def test_tipo_declarado_desconocido_se_ignora() -> None:
    assert _classify("Texto normal de un apunte.", declared="receta") == APUNTE


def test_transcripcion_por_titulo() -> None:
    assert _classify("Hola a todos.", title="Transcripción — Zoom Jonathan") == TRANSCRIPCION


def test_transcripcion_por_texto_sin_puntuacion() -> None:
    texto = " ".join(["vamos a ver que tenemos aquí esta unidad se llamaba derecho mira"] * 50)
    assert _classify(texto) == TRANSCRIPCION


def test_indice_por_nombre_o_por_densidad_de_enlaces() -> None:
    assert _classify("[[A]]", title="Universidad MOC") == INDICE
    enlaces = "\n".join(f"- [[Nota {i}]]" for i in range(10))
    assert _classify(enlaces, links=10) == INDICE


def test_comandos_por_lineas_de_shell() -> None:
    texto = "- npm install\n- npm run check-env\n- npm run init-db\n- npm run init-db:seed"
    assert _classify(texto) == COMANDOS


def test_bloque_de_codigo_no_shell_no_es_comandos() -> None:
    # Un apunte técnico con código Python sigue siendo un apunte.
    texto = (
        "Celery ejecuta tareas.\n```python\nfrom celery import Celery\n"
        "app = Celery()\n@app.task\ndef f(): ...\n```"
    )
    assert _classify(texto) == APUNTE


def test_bloque_bash_cuenta_como_comandos() -> None:
    texto = "```bash\nsudo apt update\nsudo apt install nmap\nnmap -sV host\n```"
    assert _classify(texto) == COMANDOS


def test_checklist_y_cuestionario() -> None:
    assert _classify("- [ ] uno\n- [x] dos\n- [ ] tres") == CHECKLIST
    preguntas = "- ¿Qué preguntas críticas haría el jurado?\n- ¿Cumple las normas?\n- ¿Hay errores?"
    assert _classify(preguntas) == CUESTIONARIO


def test_politicas_por_tipo() -> None:
    assert allows_relation(extraction_policy(APUNTE), "PREREQUISITE_OF")
    assert not allows_relation(extraction_policy(COMANDOS), "PREREQUISITE_OF")
    assert not allows_relation(extraction_policy(CUESTIONARIO), "PREREQUISITE_OF")
    transcripcion = extraction_policy(TRANSCRIPCION)
    assert allows_relation(transcripcion, "RELATED_TO")
    assert not allows_relation(transcripcion, "USES")
    assert not allows_entity(extraction_policy(COMANDOS), "Task")
    assert allows_entity(extraction_policy(COMANDOS), "Technology")
    assert not extraction_policy(INDICE).run_llm
    assert extraction_policy("desconocido") == extraction_policy(APUNTE)


def test_nota_llamada_index_sin_enlaces_no_es_indice() -> None:
    texto = "- npm install\n- npm run check-env\n- npm run init-db"
    assert classify_note(
        title="comandos", source_id="Work/X/Index.md", text=texto, link_count=0
    ) == (COMANDOS)
    assert classify_note(
        title="Index", source_id="Index.md", text="[[A]] [[B]] [[C]]", link_count=3
    ) == (INDICE)
