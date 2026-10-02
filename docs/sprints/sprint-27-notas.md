# Notas — Sprint 27: calidad de las recomendaciones (v1.0)

**Estado:** 🟡 Apuntes (iniciados 2026-10-02). El documento de diseño es
[doc 16](../16-calidad-del-recomendador.md); estos apuntes quedan como registro de la revisión. Originalmente:
acumula hallazgos y decisiones hasta que el alcance esté definido con el usuario. Ningún punto se
implementa sin el documento aprobado (regla del proyecto: docs antes que código).

## Contexto

La primera ventana de medición de v1.0 (2026-08-18 → 2026-09-18) no cumplió el criterio de salida
(doc 07). La revisión del 2026-10-02 de las 21 recomendaciones mostró que el problema no es solo
ruido: el detector de lagunas mide un artefacto del extractor.

## Hallazgos (2026-10-02)

1. **El prompt de extracción siembra `confidence = 0.0`.** `s7_entities.py` (y `s8`) piden
   `"confidence": 0.0-1.0` como plantilla y `llama3.2` copia el primer valor. 355 de 4.093
   entidades tienen confianza exactamente 0.0 (416 con alguna fuente en 0.0), aportadas por 418 de
   1.057 notas. `gaps_by_prerequisite` toma `confidence < 0.5` como "poco evidenciado", así que
   estos nodos encabezan siempre las lagunas. 20 de las 21 recomendaciones tienen nodo en 0.0.
2. **`PREREQUISITE_OF` bidireccional.** 70 pares A→B y B→A sobre 752 aristas del tipo. Caso
   extremo: la transcripción del Zoom con Jonathan (Depuración ↔ Derecho/Tesorería/Odontología…).
3. **Recomendaciones sin `evidence[]`.** Las 21 tienen `evidence: []`; no se pueden verificar desde
   la recomendación (regla 4 del proyecto).
4. **Procedencia mal etiquetada.** El extractor LLM no pasa `extracted_by` a `merge_node`/
   `merge_relation`; todo queda como el default `parser@v1`.
5. **Definición pasiva de "útil"** (ya en deuda técnica): `pending` sin descartar cuenta como útil.
6. **0 contradicciones** en la ventana (veredicto conservador de `llama3.2`).

## Candidatos de alcance (sin decidir)

- [ ] Prompt s7/s8 sin plantilla `0.0-1.0`; tratar 0.0 como "ausente" al parsear.
- [x] Reparar el grafo existente: camino rápido aplicado 2026-10-02 (ver "Reprocesar" abajo).
- [x] **Rediseñar la señal de lagunas**: "mencionado mucho, sin nota propia" (decidido 2026-10-02,
      ver sección abajo).
- [ ] Filtro previo de lagunas: excluir ciclos A↔B, comandos/scripts (`npm …`, `init-db`), palabras
      sueltas en mayúsculas, encabezados/frases de sección.
- [ ] `evidence[]` en cada recomendación (fuentes del nodo y de sus aristas `PREREQUISITE_OF`).
- [ ] "Útil" = aceptada explícitamente; descartada = señal de ruido (doc 11 §10 + `recommendations_report.py`).
- [ ] `qwen3:14b` para el veredicto de contradicción.
- [ ] `extracted_by = llm@<modelo>` en el extractor.
- [x] **Capa 1 — tolerar notas desordenadas** (decidido 2026-10-02, ver sección abajo).
- [ ] _(más puntos a definir con el usuario)_

## Nueva señal de lagunas (decidido 2026-10-02)

Con el grafo reparado, "nodo `PREREQUISITE_OF` con `confidence < 0.5`" deja 5 candidatos, todos
ruido. Se reemplaza la señal principal por: **entidad mencionada en muchas notas que no tiene nota
propia**. Cambia la definición de "laguna" de doc 11 §4/§5: el documento de diseño del sprint 27 lo
registra como decisión explícita (y doc 11 se actualiza).

Medición 2026-10-02 (entidad no-`Document`, `size(sources) >= 4`, sin nodo `Document` con el mismo
`canonical_name`): **169 candidatos**. Los primeros: django (34 notas), React (24), Angular (21),
nmap (15), OWASP (13), Docker Compose (11).

Por qué esta señal:
- No depende de `PREREQUISITE_OF` (70 ciclos) ni de la `confidence` del LLM: es un conteo
  determinista sobre el grafo.
- `evidence[]` natural: las notas que la mencionan.
- El umbral de menciones filtra las palabras sueltas (`PRIMERO`, `corte`) que casi nunca se repiten.
- Volumen suficiente para el criterio de ≥1 por semana sin forzarlo.
- Se refuerza con la capa 1: la unificación de variantes elimina duplicados de la lista
  (`Postgres`/`PostgreSQL`; `Supabase` y `Django` como `Organization` y como `Technology`).

Ajustes a diseñar:
- Excluir MOCs/índices (`Universidad MOC`, 193 notas) y nombres demasiado genéricos (`IA`,
  `seguridad`). Definir cómo se detecta un MOC (nombre, frontmatter, número de enlaces salientes).
- Priorizar lo reciente: menciones nuevas en las últimas semanas, disparado por `graph.updated`
  (meta de v1.0: reaccionar a cambios reales, no a un recuento histórico).
- Tope de 1–3 recomendaciones por semana (la ráfaga de 20 del 14-sep no se revisó).
- Umbral de menciones (4 en la medición) sin tuning todavía.
- Futuro (capa 2, fuera del 27): acción "crear nota síntesis" que redacte un borrador a partir de
  las menciones, vía `WritingAgent` con `confirm=true`.

Descartadas por ahora:
- **Prerrequisitos de cursos sin nota**: depende de `PREREQUISITE_OF`, hoy lo menos fiable del grafo.
  Se revisa cuando la extracción esté sana.
- **Preguntas a `/v1/query` sin evidencia**: buena señal, pero los 597 planes locales son casi todos
  pruebas de desarrollo. Segunda fuente para cuando haya uso real.
- La señal actual por baja confianza deja de ser la principal; decidir en el diseño si se retira
  o queda detrás de la nueva.

## Calidad de las notas de origen (decidido 2026-10-02)

Muchas notas tienen faltas de ortografía, errores de tipeo y formatos distintos. Medición del
2026-10-02 sobre `node_embeddings`: **290 pares de entidades casi duplicadas** (trigramas > 0.6,
mismo tipo) sobre 4.550, ~6 %. Por frecuencia: singular/plural (`herramienta`/`herramientas`),
mezcla de idiomas (`image`/`imagen`, `model`/`modelo`), variantes de orden
(`djangorestframeworkdrf`/`drfdjangorestframework`) y, lo menos frecuente, errores de tipeo
(`coperativa`, `estadisticof`). En las 21 recomendaciones pesó más el **tipo de nota** que la
ortografía: transcripciones, listas de comandos y cuestionarios no tienen prerrequisitos.

Tres capas propuestas; **al sprint 27 entra solo la capa 1**:

1. **KOS tolera el desorden (sprint 27).**
   - Clasificar cada nota por tipo antes de extraer (transcripción, apuntes, comandos, checklist,
     borrador…) y ajustar qué relaciones se buscan por tipo; p. ej., sin `PREREQUISITE_OF` en
     transcripciones ni listas de comandos. Si el frontmatter declara `tipo:`, se respeta.
     La lógica vive en el núcleo (ADR-0001): el conector solo aporta el frontmatter como metadato.
   - Resolución de entidades más tolerante: singular/plural, español/inglés, orden de palabras.
     Medir contra los 290 pares para no fusionar cosas distintas (`angular5` ≠ `angular6`).
   - Normalizar el texto solo para el extractor (espacios, mayúsculas sueltas, muletillas de
     transcripción); la evidencia (`evidence[]`) sigue citando el texto original.
2. **KOS ayuda a ordenar el vault (después de cerrar v1.0).** Tipo de recomendación
   "mantenimiento de nota" (ortografía, frontmatter, entidades a unir), aplicada vía
   `WritingAgent` con `confirm=true` (regla 7). Previsto en doc 11 §4 ("reorganización de
   Obsidian"). No cuenta para el criterio de v1.0 salvo cambio explícito del criterio.
3. **Formato hacia adelante (usuario, en paralelo, sin código).** Plantillas de Templater con
   frontmatter mínimo (`tipo:`, `tema:`) para los tipos de nota frecuentes.

## Reprocesar el grafo

- **Decidido 2026-10-02: camino rápido, en local** (antes de la fase D de Railway, para migrar
  datos limpios; Supabase/Aura siguen vacíos).
- **Aplicado 2026-10-02** con `scripts/repair_zero_confidence.py --apply`: cada `0.0` de
  `source_confidences` pasa al default neutro de `EntityCandidate` (0.5) y `confidence` se recalcula
  con la fórmula de doc 04 §5, sin bajar nunca un valor. No toca `Document` ni nodos `locked`.
  584 nodos con algún 0.0, 373 con `confidence` modificada. Respaldo local en
  `backups/repair_zero_confidence_20261002T202753Z.json`.
- No recupera la confianza real. La re-extracción fiel (418 notas, ~8 h) queda como opción
  posterior, una vez corregido el prompt.

### Consecuencia: el detector de lagunas se queda casi sin señal

Candidatos de `gaps_by_prerequisite` (nodos `PREREQUISITE_OF` con `confidence < 0.5`): **35 antes
de la reparación → 5 después**, y los 5 también son ruido:

- `Excel` y `criterios`: entidades que el LLM clasificó como `Document` (clasificación de tipos,
  deuda conocida). Por eso el script no las tocó.
- `Reconocimiento ↔ Escaneo`: otro ciclo `PREREQUISITE_OF` bidireccional.
- `eficiencia de desempeño`: frase de la nota "Correcciones" de la tesis.

Conclusión: casi toda la señal de lagunas de la primera ventana venía del bug del 0.0. Con datos
limpios, "baja confianza del nodo" no es un proxy útil de "laguna de conocimiento". El sprint 27
tiene que **rediseñar la señal de lagunas**, no solo filtrar ruido. Si no, la próxima ventana
fallará por falta de recomendaciones en vez de por exceso de ruido.

## Revisión de las 21 recomendaciones (línea base)

**Veredicto del usuario 2026-10-02: las 21 no son útiles (0/21).** Registradas como `dismissed` en
Postgres local con motivo (mismo servicio que `PATCH /v1/recommendations/{id}`); al estar
descartadas, `has_active_recommendation` evita que reaparezcan.

| # | Recomendación | Nota de origen | Causa principal |
|---|---|---|---|
| 1 | Hashcat | Anteproyecto V2, Kali Linux | Mención en una lista, no prerrequisito; el nodo ya estaba en 1.0 |
| 2–4, 6, 20, 21 | Derecho, Tesorería, Odontología, Centro de costo, Depuración, Ciencias administrativas | Transcripción Zoom Jonathan | Unidades de una tabla; ciclo `PREREQUISITE_OF`; confidence 0.0 |
| 5 | K-medias | No supervisado | El texto enumera algoritmos, no los ordena; confidence 0.0 |
| 7, 9–12 | preguntas críticas, análisis de resultados, conclusiones, defender con mayor solidez, normas de titulación | Correcciones (tesis) | Frases de un cuestionario al jurado; confidence 0.0 |
| 8 | corte | Entrada de datos | Ejercicio de programación; confidence 0.0 |
| 13–15 | init-db, check-env, install | comandos | Pasos de setup (comandos); confidence 0.0 |
| 16 | PRIMERO | Clase 14 | Palabra en mayúsculas de una frase; confidence 0.0 |
| 17 | Excel | Puntos a considerar | Tipo mal clasificado (`Document`); confidence 0.0 |
| 18–19 | npm run lint, npm run build | vue.js | Comandos; confidence 0.0 |
