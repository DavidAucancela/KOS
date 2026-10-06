"""Tipo de nota antes de extraer (doc 16 §3.2a).

Una transcripción de reunión, una lista de comandos o un cuestionario no tienen
"prerrequisitos", pero s7/s8 los trataban igual que unos apuntes de clase: de ahí
salía buena parte del ruido de la primera ventana de medición de v1.0. Esta etapa
clasifica la nota con heurísticas deterministas (sin LLM: barato, reproducible y
auditable) y `extraction_policy` dice qué se extrae según el tipo.

No conoce ninguna fuente concreta (ADR-0001): recibe título, identificador, texto y
cantidad de enlaces. Si la fuente declaró un tipo (`declared_kind`, que el conector
traduce desde lo que la fuente tenga, p. ej. el frontmatter `tipo:` de Obsidian), se
respeta. Los umbrales son el primer corte y se calibran contra una muestra etiquetada
a mano del vault real (doc 16 §3.2a); el default (`apunte`) conserva el
comportamiento anterior, así que un error de clasificación no empeora lo que había.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

APUNTE = "apunte"
TRANSCRIPCION = "transcripcion"
COMANDOS = "comandos"
CHECKLIST = "checklist"
CUESTIONARIO = "cuestionario"
INDICE = "indice"

NOTE_KINDS = frozenset({APUNTE, TRANSCRIPCION, COMANDOS, CHECKLIST, CUESTIONARIO, INDICE})

# Alias en español/inglés que una fuente puede declarar (frontmatter `tipo:`).
_DECLARED_ALIASES = {
    "apunte": APUNTE,
    "apuntes": APUNTE,
    "nota": APUNTE,
    "transcripcion": TRANSCRIPCION,
    "transcript": TRANSCRIPCION,
    "reunion": TRANSCRIPCION,
    "comandos": COMANDOS,
    "commands": COMANDOS,
    "checklist": CHECKLIST,
    "cuestionario": CUESTIONARIO,
    "preguntas": CUESTIONARIO,
    "indice": INDICE,
    "moc": INDICE,
}

# Umbrales del primer corte (sin tuning todavía, doc 16 §3.2a).
INDEX_MIN_LINKS = 8
INDEX_LINKS_PER_LINE = 0.5
INDEX_NAMED_MIN_LINKS = 3
COMMANDS_MIN_LINES = 3
COMMANDS_LINE_RATIO = 0.4
CHECKLIST_LINE_RATIO = 0.5
QUESTION_MIN_LINES = 3
QUESTION_LINE_RATIO = 0.3
TRANSCRIPT_MIN_WORDS = 400
TRANSCRIPT_WORDS_PER_SENTENCE = 45

_COMMAND_PREFIXES = (
    "$ ",
    "apt ",
    "brew ",
    "cd ",
    "curl ",
    "docker ",
    "git ",
    "kubectl ",
    "make ",
    "npm ",
    "npx ",
    "pip ",
    "pnpm ",
    "python ",
    "sudo ",
    "uv ",
    "wget ",
    "yarn ",
)
# Solo los bloques de shell cuentan como comandos: un bloque de Python o SQL es
# código de un apunte técnico, no una lista de pasos.
_SHELL_FENCE_LANGS = frozenset({"bash", "sh", "shell", "zsh", "cmd", "powershell", "console"})
_LIST_MARKER_RE = re.compile(r"^(?:[-*+]|\d+[.)])\s+")
_CHECKBOX_RE = re.compile(r"^[-*+]\s+\[[ xX]\]")
_SENTENCE_END_RE = re.compile(r"[.!?…]")
_WORD_RE = re.compile(r"\w+")
_TITLE_TOKEN_RE = re.compile(r"[a-z0-9]+")


@dataclass(frozen=True)
class ExtractionPolicy:
    """Qué se extrae de una nota según su tipo. `None` = sin restricción."""

    run_llm: bool = True
    entity_types: frozenset[str] | None = None
    relation_types: frozenset[str] | None = None
    excluded_relation_types: frozenset[str] = frozenset()


_NO_PREREQUISITES = frozenset({"PREREQUISITE_OF"})

_POLICIES = {
    APUNTE: ExtractionPolicy(),
    TRANSCRIPCION: ExtractionPolicy(relation_types=frozenset({"RELATED_TO", "MENTIONS"})),
    COMANDOS: ExtractionPolicy(
        entity_types=frozenset({"Technology"}), excluded_relation_types=_NO_PREREQUISITES
    ),
    CHECKLIST: ExtractionPolicy(excluded_relation_types=_NO_PREREQUISITES),
    CUESTIONARIO: ExtractionPolicy(excluded_relation_types=_NO_PREREQUISITES),
    # Un índice (MOC) solo existe como nodo `Document` con sus wikilinks.
    INDICE: ExtractionPolicy(run_llm=False),
}


def extraction_policy(kind: str) -> ExtractionPolicy:
    return _POLICIES.get(kind, _POLICIES[APUNTE])


def allows_relation(policy: ExtractionPolicy, relation_type: str) -> bool:
    if relation_type in policy.excluded_relation_types:
        return False
    return policy.relation_types is None or relation_type in policy.relation_types


def allows_entity(policy: ExtractionPolicy, entity_type: str) -> bool:
    return policy.entity_types is None or entity_type in policy.entity_types


def _normalized_declared(declared_kind: str | None) -> str | None:
    if not declared_kind:
        return None
    key = declared_kind.strip().lower()
    key = key.replace("ó", "o").replace("ú", "u").replace("í", "i")
    return _DECLARED_ALIASES.get(key)


def _title_tokens(title: str, source_id: str) -> set[str]:
    text = f"{title} {source_id}".lower()
    text = text.replace("ó", "o").replace("í", "i").replace("ú", "u")
    return set(_TITLE_TOKEN_RE.findall(text))


def _is_command_line(line: str) -> bool:
    stripped = _LIST_MARKER_RE.sub("", line).strip("` ")
    return stripped.startswith(_COMMAND_PREFIXES)


def classify_note(
    *, title: str, source_id: str, text: str, link_count: int, declared_kind: str | None = None
) -> str:
    """Tipo de la nota, uno de `NOTE_KINDS`."""
    declared = _normalized_declared(declared_kind)
    if declared is not None:
        return declared

    tokens = _title_tokens(title, source_id)
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    n_lines = max(1, len(lines))

    # "index" en el nombre solo cuenta si la nota de verdad enlaza a otras: hay notas
    # llamadas `Index.md` que son listas de comandos sin un solo enlace.
    named_index = "moc" in tokens or ("index" in tokens and link_count >= INDEX_NAMED_MIN_LINKS)
    if named_index or (
        link_count >= INDEX_MIN_LINKS and link_count / n_lines >= INDEX_LINKS_PER_LINE
    ):
        return INDICE

    if any(token.startswith("transcrip") for token in tokens):
        return TRANSCRIPCION
    words = len(_WORD_RE.findall(text))
    sentences = max(1, len(_SENTENCE_END_RE.findall(text)))
    if words >= TRANSCRIPT_MIN_WORDS and words / sentences >= TRANSCRIPT_WORDS_PER_SENTENCE:
        return TRANSCRIPCION

    in_code = False
    in_shell = False
    command_lines = 0
    for line in lines:
        if line.startswith("```"):
            in_code = not in_code
            in_shell = in_code and line[3:].strip().lower() in _SHELL_FENCE_LANGS
            continue
        if in_shell or (not in_code and _is_command_line(line)):
            command_lines += 1
    if {"comandos", "commands", "comands"} & tokens or (
        command_lines >= COMMANDS_MIN_LINES and command_lines / n_lines >= COMMANDS_LINE_RATIO
    ):
        return COMANDOS

    if sum(1 for line in lines if _CHECKBOX_RE.match(line)) / n_lines >= CHECKLIST_LINE_RATIO:
        return CHECKLIST

    questions = sum(1 for line in lines if line.rstrip("*_ ").endswith("?"))
    if questions >= QUESTION_MIN_LINES and questions / n_lines >= QUESTION_LINE_RATIO:
        return CUESTIONARIO

    return APUNTE
