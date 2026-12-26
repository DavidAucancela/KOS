# 16 — Calidad del Recomendador: señal de lagunas, notas desordenadas y medición (Sprint 27)

**Estado:** 🟢 §3.1 y §3.2 aprobadas (2026-10-06) con la reconstrucción del grafo (§3.7).
§3.3 (con los ajustes de §3.11), §3.4, §3.5 y el registro de fallos de extracción aprobadas e
implementadas (2026-12-23). **§3.6 queda aplazada** por decisión del usuario.

**Relación con otros documentos:** corrige y amplía [doc 11](11-recomendador-e-inteligencia-proactiva.md)
§4 (definición de laguna), §5 (generación) y §10 (qué cuenta como útil); toca el pipeline de
[doc 05](05-ingesta-y-actualizacion.md) y la resolución de entidades de
[doc 12](12-calidad-de-extraccion-de-entidades-y-relaciones.md). Los hallazgos y decisiones
originales están en [`sprints/sprint-27-notas.md`](sprints/sprint-27-notas.md).

## 1. Por qué

La primera ventana de medición de v1.0 (2026-08-18 → 2026-09-18) no cumplió el criterio de salida
(doc 07). En la revisión del 2026-10-02 el usuario juzgó las 21 recomendaciones una por una:
**0 de 21 útiles**. La causa no es solo ruido; la señal medía un artefacto:

1. **El extractor sembraba `confidence = 0.0`.** Los prompts de s7/s8 muestran
   `"confidence": 0.0-1.0` como plantilla y `llama3.2` copia el primer valor. Afectó a 418 de
   1.057 notas. 20 de las 21 recomendaciones apuntaban a nodos en 0.0.
2. **La señal de laguna dependía de ese artefacto.** "Nodo `PREREQUISITE_OF` con
   `confidence < 0.5`" pasó de 35 candidatos a 5 tras reparar el grafo (2026-10-02,
   `scripts/repair_zero_confidence.py`), y los 5 restantes también son ruido.
3. **`PREREQUISITE_OF` es la relación menos fiable del grafo:** 70 pares bidireccionales (A→B y
   B→A) sobre 752 aristas.
4. **El tipo de nota pesa más que la ortografía.** Transcripciones de reuniones, listas de
   comandos y cuestionarios se extraen igual que unos apuntes de clase, y generan "prerrequisitos"
   sin sentido.
5. **Notas desordenadas.** 290 pares de entidades casi duplicadas sobre 4.550 (~6 %), sobre todo
   singular/plural, mezcla español/inglés y variantes de orden; los errores de tipeo son minoría.
6. **Las recomendaciones de laguna no traen `evidence[]`**: el usuario no puede verificarlas
   desde la recomendación.
7. **"Útil" era pasivo**: una recomendación que nadie abre contaba como útil a los 7 días.
8. **0 contradicciones** en la ventana: el veredicto de `llama3.2` es demasiado conservador.
9. **Procedencia mal etiquetada:** lo que extrae el LLM queda como `extracted_by = "parser@v1"`.

## 2. Objetivo

Que la segunda ventana de medición mida utilidad real: recomendaciones que nacen de una señal
verificable, que traen su evidencia y que se cuentan solo si el usuario las acepta.

**El sprint se da por cerrado cuando:**
- todas las piezas de §3 están en `main` con pruebas;
- una pasada del Recomendador sobre el vault real produce candidatos de laguna que el usuario
  revisa en la demo (§6) y considera plausibles;
- arranca la segunda ventana (§7).

Cerrar el sprint **no** cierra v1.0: eso lo decide la ventana.

## 3. Alcance

### 3.1 Extracción sana

- **Prompts s7/s8 sin plantilla numérica ambigua.** Se describe la escala en palabras y se da un
  ejemplo con un valor concreto distinto de los extremos. Al parsear, un `0.0` exacto se trata
  como "valor ausente" y toma el default del esquema (`EntityCandidate`/`RelationCandidate`:
  0.5), igual que hizo la reparación.
- **`extracted_by` real.** `graph_sync.py` pasa `extracted_by="llm@<modelo>"` a `merge_node`/
  `merge_relation` en la rama del LLM. Las ramas estructurales conservan su etiqueta. Los datos
  existentes no se re-etiquetan (no se puede distinguir con certeza su origen).
- **Ciclos `PREREQUISITE_OF`.** Si al escribir A→B ya existe B→A, ninguna de las dos se sostiene
  como prerrequisito: ambas se degradan a `RELATED_TO` conservando fuentes y confianza máxima.
  Un script de una sola vez (`--dry-run` por defecto, respaldo como el de la reparación) aplica
  la misma regla a los 70 pares existentes.

### 3.2 Capa 1: tolerar notas desordenadas

**a) Tipo de nota antes de extraer.** Nueva etapa del pipeline en el núcleo (entre s2 y s7), sin
conocimiento de Obsidian (ADR-0001). Tipos iniciales:

| Tipo | Señales (heurísticas deterministas) | Qué se extrae |
|---|---|---|
| `apunte` (default) | — | entidades + todas las relaciones |
| `transcripcion` | título/ruta con "transcripción"; líneas largas casi sin puntuación | entidades; relaciones solo `RELATED_TO`/`MENTIONS` |
| `comandos` | alta proporción de líneas que empiezan por un comando o bloques de código | entidades `Technology`; sin `PREREQUISITE_OF` |
| `checklist` / `cuestionario` | alta proporción de `- [ ]` o de líneas terminadas en `?` | entidades; sin `PREREQUISITE_OF` |
| `indice` (MOC) | alta proporción de enlaces sobre texto; nombre con "MOC" | solo la nota como `Document`; excluida de la señal de lagunas |

- Si la fuente declara un tipo, se respeta. El conector de Obsidian traduce el frontmatter `tipo:`
  a un metadato genérico (`source_metadata["declared_kind"]`); el núcleo no lee frontmatter.
  Hoy ninguna nota lo usa, así que la heurística es la que decide.
- El tipo se guarda en los metadatos del documento para auditarlo y para la señal de lagunas.
- Sin LLM en esta etapa en el primer corte: más barato, reproducible y auditable. Los umbrales se
  calibran contra una muestra etiquetada a mano del vault real (≥30 notas, incluidas las de las 21).

**b) Resolución de entidades más tolerante.**
- Diferencia solo de plural (`riesgo`/`riesgos`, `header`/`headers`) en el mismo tipo: se fusiona
  sin pasar por el LLM.
- Variantes de idioma y de orden (`image`/`imagen`, `DRF Django REST Framework`/`Django REST
  Framework DRF`): entran como candidatos al veredicto del LLM que ya existe (doc 12 §3), con el
  umbral de trigramas ajustado.
- Variantes que no deben fusionarse (`angular5` ≠ `angular6`): regla explícita para nombres que
  solo difieren en números.
- **Medición obligatoria**: etiquetar a mano una muestra de los 290 pares (fusionar / no
  fusionar) y reportar precisión antes y después. Sin esa cifra la pieza no se da por terminada.
- **Duplicados existentes:** no hace falta un script de fusión: la reconstrucción limpia (§3.7)
  vuelve a resolver todas las entidades con estas reglas.
- **Medición 2026-10-06** sobre los 295 pares casi duplicados de ese día: la regla de plural
  fusiona **59** y, revisados uno por uno, los 59 son la misma entidad (`endpoint`/`endpoints`,
  `riesgo`/`riesgos`, `transaccion`/`transacciones`…). La regla de números bloquea **40**, casi
  todos correctamente (`angular1`…`angular7`, `iso27001`/`iso27002`, notas `correcciones` con
  fecha); el único discutible es `sqlite`/`sqlite3`, que queda separado (lado seguro). Los
  ~196 pares restantes siguen pasando por el veredicto del LLM.

**c) Texto normalizado solo para el extractor.** Antes de s7/s8 se limpian espacios, palabras
sueltas en mayúsculas usadas como énfasis ("PRIMERO") y muletillas de transcripción. Los chunks y
la evidencia siguen citando el texto original.

### 3.3 Nueva señal de lagunas: "lo mencionas mucho, no tiene nota propia"

Reemplaza la señal por baja confianza (§1.2), que se retira del flujo de generación; la función
queda en el código, sin uso, por si `KNOWS`/`Person` llegan algún día.

**Candidato:** entidad no-`Document` que

- aparece en **≥ N notas distintas** (N = 4 en la medición del 2026-10-02, sin tuning todavía);
- **no tiene nota propia**: ningún nodo `Document` con el mismo `canonical_name` ni con alguno de
  sus alias;
- no proviene solo de notas `indice` ni `plantilla`;
- no está en una lista corta de términos demasiado genéricos (`IA`, `seguridad`…), mantenida
  en el núcleo y ampliable.

Medición del 2026-10-02 sin estos filtros: 169 candidatos. Los primeros: django (34 notas), React
(24), Angular (21), nmap (15), OWASP (13), Docker Compose (11).

**Enfoque (2026-12-24):** el usuario quiere lagunas sobre sus proyectos, no sobre herramientas
genéricas. Con `KOS_GAP_FOCUS` (nombres separados por comas) solo esos temas son candidatos y
además cuentan las notas que los llevan en el título o en la ruta. Vacío = cualquier concepto.
No se usa el tipo `Project` del grafo: también marca así `Django` o `backend`.

**Ajustes (2026-12-26):** el `README` o `Index` de una carpeta cuenta como nota propia del tema
que da nombre a la carpeta, porque ya lo resume. Y no se cita una nota que nombra 3 o más temas
de enfoque: es un listado (portada o índice general) y no explica ninguno.

**Prioridad:** gana lo que creció recientemente, no el total histórico. Se ordena por menciones
en notas modificadas en las últimas 4 semanas y luego por total. Así la recomendación responde a
un cambio real del vault (meta de v1.0) y no es siempre "django".

**Ritmo:** tope de **3 recomendaciones de laguna por semana** (contadas en Postgres sobre los
últimos 7 días), además del tope por pasada que ya existe. La ráfaga de 20 del 14-sep no la
revisó nadie.

**Texto:** "Mencionas *django* en 34 notas (6 en el último mes) pero no tienes una nota que lo
explique. ¿Vale la pena escribir una?"

**Evidencia:** hasta 5 notas que la mencionan, cada una con `doc_id`, `title`, `chunk_id` y una
cita breve del chunk donde aparece.

**Deduplicación:** se mantiene `has_active_recommendation` por entidad. Una laguna descartada no
vuelve.

### 3.4 `evidence[]` en toda recomendación

Ninguna recomendación se guarda con `evidence` vacío (regla 4 del proyecto, aplicada también al
Recomendador). Las lagunas usan §3.3; las contradicciones ya citan sus dos chunks. Una prueba
falla si alguna rama intenta guardar una recomendación sin evidencia.

### 3.5 "Útil" = aceptada

- Una recomendación cuenta como útil **solo si el usuario la marca `accepted`**. Desaparece el
  conteo pasivo de 7 días.
- Las descartadas se reportan como **tasa de ruido** (descartadas / decididas).
- Las que siguen `pending` al cerrar la semana se reportan aparte, como "sin revisar"; no cuentan
  a favor ni en contra.
- Cambia `scripts/recommendations_report.py`, la métrica `kos_recommendations_created` si hace
  falta, doc 11 §10 y la nota del criterio en doc 07. El texto del criterio ("≥1 útil por semana
  durante un mes") no cambia; cambia qué significa "útil".

### 3.6 Contradicciones con `qwen3:14b`

El veredicto de contradicción usa `qwen3:14b` (ya descargado en Ollama) mediante configuración,
sin tocar el resto de las tareas. Antes de adoptarlo: medir latencia y memoria en la máquina del
usuario con los pares candidatos de una pasada real. Si no es viable, queda `llama3.2` y se
documenta el motivo.

### 3.7 Re-escaneo completo del vault (aprobado 2026-10-06)

Con §3.1 y §3.2 implementadas, el grafo se reconstruye desde cero en vez de re-extraer encima:
`backfill_graph_extraction.py` solo suma (MERGE) y nunca borra la basura vieja (`PRIMERO`,
`init-db`, ciclos).

1. **Ensayo** con ~30 notas (incluidas las de origen de las 21 recomendaciones) y comparación de
   métricas antes/después: nodos con 0.0, ciclos `PREREQUISITE_OF`, pares casi duplicados y
   candidatos de laguna. Si no mejoran, se ajusta antes del escaneo completo.
2. **Respaldo** completo de Postgres y Neo4j, con `make dev` apagado.
3. **Limpieza** (destructiva; el usuario la confirma explícitamente en el momento): se borran
   entidades y relaciones extraídas por el LLM. Se conservan los nodos `Document`, las aristas
   estructurales (wikilinks, tags), las correcciones manuales (`locked`/`rejected`: 4 nodos y 5
   aristas al 2026-10-06), `memory_items` y el historial de recomendaciones.
4. **Re-escaneo** de las 762 notas (~70 s por nota, ≈ 15 h) en tandas que se pueden reanudar.
5. **Verificación** con las métricas del ensayo sobre todo el vault. La fase D de Railway migra
   después los datos ya limpios.

### 3.8 Hallazgos del ensayo (2026-10-06)

- **Confianza del LLM sin señal.** Con el prompt nuevo ya no aparece el 0.0, pero `llama3.2`
  copia el valor del ejemplo (0.8): en la transcripción del Zoom, las 12 entidades salieron con
  0.8. La confianza que reporta el modelo sigue sin medir nada. No bloquea el plan, porque la
  señal de lagunas de §3.3 cuenta menciones y no usa esa confianza; no construir nada encima de
  ella mientras el modelo sea este.
- **Notas de iCloud sin descargar.** El sync leía como vacías las notas `dataless` y reemplazaba
  la versión buena. Arreglado en el conector (ver deuda técnica). El re-escaneo de §3.7 no lee el
  vault (re-extrae desde los chunks de Postgres), así que no lo afecta.
- **Timeouts de Ollama** (120 s por llamada): cortaron el ensayo. El re-escaneo debe registrar la
  nota fallida, seguir y permitir reintentar solo las fallidas, en vez de reprocesar el prefijo
  (trampa de `--limit N` documentada en la deuda técnica).

### 3.9 Resultado del ensayo (2026-10-06)

Extracción nueva (§3.1 + §3.2, con tope de 1.024 tokens por respuesta) sobre 30 notas: las 10 de
origen de las 21 recomendaciones y 20 al azar, en modo lectura (sin escribir en el grafo),
comparada con lo que esas notas aportan hoy al grafo. 28 notas comparables (2 sin chunks).

| Métrica | Grafo actual | Extracción nueva |
|---|---|---|
| Entidades | 296 | 180 |
| Aristas `PREREQUISITE_OF` | 127 | 12 |
| Ciclos A↔B | 14 | 1 |
| Entidades con 0.0 sembrado | 96 | 0 |
| Notas fallidas | — | 0 de 28 (con el tope de tokens; sin él, el modelo entraba en bucle) |

- Desaparecen las entidades basura de las 21 (`PRIMERO`, `captura de ese momento`,
  `init-db`…); la transcripción del Zoom pasa de 14 prerrequisitos a 0.
- Tiempo de extracción: media 22 s por nota, mediana 18 s, máximo 110 s. Sin contar resolución
  de entidades ni relaciones cross-documento; la estimación de ~15 h para el vault sigue siendo
  razonable.
- **Ruido que sigue:** el LLM extrae como entidad el nombre de un MOC enlazado (`Universidad MOC`
  aparece en 6 de las 20 notas al azar). Ya está cubierto por la arista estructural del wikilink;
  candidato a filtro: descartar entidades cuyo nombre coincide con un wikilink de la misma nota.
  También quedan entidades raras sueltas (`Padre Entonces`, `Joffrey`), que con una sola mención
  no llegan a la señal de lagunas (umbral de 4 notas).
- Una enumeración todavía se lee a veces como prerrequisitos ("No supervisado": 5 aristas,
  1 ciclo), aunque mucho menos que antes.

**Filtro de índices enlazados (2026-10-07).** Medido sobre el grafo actual: 706 entidades
coinciden con un wikilink de su propia nota, pero solo 241 son MOC; las otras 465 son conceptos
con nota propia (`django`, `docker`, `owasp`) y no deben perderse. Por eso el filtro descarta
solo las entidades cuyo nombre coincide con un destino de tipo `indice` (clasificado con el
mismo clasificador determinista de §3.2a, sin LLM). Al medirlo apareció un bug previo:
`resolve_note_targets` no encontraba notas cuyo `title` no es el nombre del archivo
(`_MOCs/Universidad MOC.md` tiene título "🎓 Universidad — MOC"), así que esos wikilinks quedaban
colgantes. Ahora también resuelve por el nombre del archivo y sigue sin adivinar los ambiguos.
Resultado en modo lectura: los wikilinks resueltos pasan de 651 a 1.223 de 1.767, el filtro
descarta 242 entidades (todas nombres de índice) y no se escapa ningún MOC. Las aristas
estructurales nuevas aparecen con el re-escaneo de §3.7.

### 3.10 Resultado del re-escaneo completo (2026-10-08)

Limpieza (2026-10-07) y re-escaneo de las 762 notas en 9 h 25 min (media 40 s, mediana 13 s,
máximo 52 min en una sola nota de 341 entidades), sin notas fallidas. Comparación contra el
respaldo previo, restaurado en una copia desechable; métricas completas en
`~/kos-backups/2026-10-07/metricas-*.json`. "Entidad" = todo nodo que no es nota
(`extracted_by = obsidian.note`), incluidas las entidades que el LLM tipa `Document`.

| Métrica | Antes | Después |
|---|---|---|
| Ciclos `PREREQUISITE_OF` A↔B | 71 | **0** |
| Entidades con 0.0 sembrado | 14 | **0** |
| Basura conocida (`PRIMERO`, `init-db`, `captura de ese momento`…) | 5 | 2 (`corte`, `Padre Entonces`) |
| Entidades sin ninguna arista | 1.381 | **185** |
| Aristas de wikilink | 437 | **1.228** |
| Pares casi duplicados (trigramas > 0.6, mismo tipo) | 322 | 292 |
| …de ellos, singular/plural | 59 | **3** |
| Entidades con nombre de índice/MOC | 58 | 24 |
| Notas con tipo asignado | 0 | 761 (682 apunte, 34 índice, 29 comandos…) |
| Aristas `PREREQUISITE_OF` | 772 | 829 |
| Entidades | 4.434 | 5.073 |
| Candidatos de laguna (≥4 notas, sin nota propia por nombre de archivo o título) | 137 | 227 |

**Incidencias durante la verificación (corregidas el mismo día):**
- La limpieza excluyó toda la etiqueta `:Document` y dejó 317 entidades viejas que el LLM había
  tipado `Document`. Al borrarlas cayeron también los nodos de 18 notas (los MOC e índices), que
  el MERGE había fusionado con esas entidades por compartir nombre canónico. Se rehicieron las
  aristas estructurales de las 762 notas (sin LLM): ninguna nota sin nodo, 1.228 wikilinks.
- Los 11 nodos conservados por correcciones manuales arrastraban las fuentes viejas
  (`Universidad MOC`: 193). Se recalcularon a partir de las aristas nota→entidad del re-escaneo.

**Lo que sigue mal o se puede mejorar** (candidatos, no aprobados):
1. **`PREREQUISITE_OF` sigue siendo ruido.** En una muestra de 25, unas 5 se sostienen y varias
   van al revés (`SSMS → SQL Server`, `migrations → makemigrations`); 25 notas aportan 407 de
   829. §3.3 ya no la usa para lagunas, pero ensucia el grafo que ven los agentes.
2. **Fallos silenciosos de extracción.** 160 apuntes quedaron con 0 entidades. Al repetir los 34
   de más de 1.000 caracteres: JSON cortado por el tope de 1.024 tokens (8 chunks), tipos
   inventados (`Package`, `Location`, `Language`), negativas del modelo ("no puedo leer el
   documento") y, en ~20 notas de clase, el modelo solo devuelve el MOC enlazado (que el filtro
   descarta) e ignora el contenido. El parser convierte todo eso en `[]` sin registrarlo.
3. **Mismo nombre en varios tipos.** 499 nombres canónicos existen en 2 o más tipos (1.122
   nodos): `Django` es Technology, Organization y Project. Es polisemia permitida (doc 02), pero con
   `llama3.2` es casi siempre ruido de tipo, y reparte las menciones de una misma cosa.
4. **La señal de §3.3 necesita tres ajustes para ser justa:** comparar contra el nombre de
   archivo y el título de la nota (el nombre canónico del nodo de nota incluye la carpeta, así
   que `Django` parece no tener nota propia), agrupar por nombre sin importar el tipo, y excluir
   palabras genéricas y nombres de la ontología (`Project`, `Task`, `Event`, `usuario`,
   `sistema`, `backend`). De los 40 primeros candidatos, unos 25 son plausibles (PostgreSQL,
   GitHub, Node.js, TypeScript, Pinecone, pgvector, Kali, MCP).
5. **Alias sin unir:** `Postgres`/`PostgreSQL`, `Node`/`Node.js`, `git`/`GitHub` (este último
   no debe unirse). Los pares restantes son sobre todo idioma (`repositories`/`repositorio`) y
   compuestos (`concurrencia`/`control de concurrencia`), que no conviene fusionar por regla.
6. **Calidad de entidades sueltas:** en una muestra de 40, ~la mitad son útiles; el resto son
   frases (`see you later`), palabras genéricas (`artículo`, `Tutorial`), identificadores de
   código (`UsuarioNoEncontrado`, `BusquedaSemanticaService` tipado `Event`) y erratas
   (`embbedings`, `Etical hacking`).
7. **Confianza sin señal:** 2.839 de 5.073 entidades tienen exactamente 0.8, el valor del
   ejemplo del prompt (§3.8). Sigue sin poder usarse.
8. **Colisión de etiquetas `Document`:** el LLM puede extraer una entidad tipo `Document` cuyo
   nombre canónico coincida con el de una nota de la raíz del vault, y el MERGE las fusionaría
   (pisando `sources` del nodo de nota). Hoy no hay ningún caso, pero el riesgo es estructural.
9. **Co-ocurrencia topada:** la pasada final escribió exactamente 200 aristas, el tope
   `COOCCURRENCE_MAX_PAIRS`; con el grafo completo hay más pares candidatos que el tope.

### 3.11 Ajustes aprobados a §3.3 y registro de fallos (2026-12-23)

- **Nota propia:** se compara contra el nombre de archivo (sin carpeta) y el título, no contra el
  nombre canónico del nodo de nota.
- **Varios tipos:** las menciones se agrupan por nombre. La recomendación apunta a todos los nodos
  del grupo, y se deduplica por solapamiento.
- **Genéricos:** la lista vive en `kos_core/gaps.py` e incluye los nombres de la ontología.
- **Índices y plantillas:** no cuentan como mención. Es más estricto que el "no proviene solo de"
  de §3.3.
- **Citas:** palabra completa (admite plural). Sin ninguna cita literal no hay recomendación.
- **Fallos de extracción:** se guardan en `extraction_issues` del nodo de la nota, en el log y en
  el progreso del re-escaneo (respuesta que no es JSON, elementos inválidos, nota de 1.000
  caracteres o más sin entidades). Solo se anota al volver a extraer una nota: las 160 del
  re-escaneo de octubre no quedan marcadas todavía.
- **Demo:** `scripts/preview_gaps.py` (solo lectura).

## 4. Fuera de alcance

- Capa 2 (recomendaciones de mantenimiento del vault: ortografía, frontmatter, entidades a unir,
  "crear nota síntesis") y capa 3 (plantillas de Templater): después de cerrar v1.0.
- `KNOWS`/`Person` real, señal por prerrequisitos de cursos y señal por preguntas sin evidencia
  (ver notas del sprint).
- Despliegue en Railway (fase D): la segunda ventana corre en local.

## 5. Cambios en otros documentos (se aplican al implementar)

- **Doc 11:** §4, nueva definición de laguna (reemplaza la del Sprint 23); §5, prioridad, tope
  semanal y evidencia; §10, "útil" = aceptada.
- **Doc 07:** nota de v1.0 sobre la segunda ventana y la nueva definición de "útil".
- **Doc 05:** nueva etapa de tipo de nota en el pipeline.
- **Doc 12:** reglas de fusión por plural y por números.
- **Doc 08:** entrada del Sprint 27. **Deuda técnica:** cerrar "definición pasiva de útil",
  "ruido en las lagunas" y "0 contradicciones" si corresponde.

## 6. Verificación y demo

- Pruebas unitarias de cada pieza: clasificador de tipo, reglas de fusión, señal de lagunas,
  tope semanal, evidencia obligatoria, parseo de 0.0.
- Pruebas de integración contra Postgres/Neo4j locales para la consulta de candidatos.
- **Demo con el vault real:** una pasada del Recomendador en modo lectura que imprime los 10
  primeros candidatos de laguna con su evidencia. El usuario los revisa antes de arrancar la
  ventana. Si menos de la mitad le parecen plausibles, se ajusta antes de medir.

## 7. Segunda ventana de medición

- **Dónde:** local (Supabase/Aura siguen vacíos).
- **Duración:** 4 semanas desde el arranque.
- **Condición operativa:** KOS tiene que estar corriendo (`make dev`) y sincronizando el vault.
  La primera ventana tuvo semanas en cero también por falta de actividad; se registrará en el
  reporte qué semanas hubo ingesta.
- **Revisión:** el usuario acepta o descarta cada recomendación al menos una vez por semana.
- **Cierre:** ≥1 recomendación aceptada en cada una de las 4 semanas → v1.0 se cierra. Si no,
  el reporte separa "no hubo recomendaciones", "hubo pero se descartaron" y "no se revisaron".

## 8. Riesgos

- **Señal demasiado obvia.** "Mencionas django en 34 notas" puede ser cierto pero inútil si ya lo
  dominas. La demo (§6) es el filtro; si pasa, la mitigación es dar más peso a lo reciente.
- **Fusiones incorrectas.** Una regla de plural mal aplicada une entidades distintas. Por eso hace
  falta medir sobre los 290 pares y no aplicar la fusión de existentes sin revisión.
- **Heurísticas de tipo de nota frágiles.** Se calibran con muestra etiquetada; el default
  (`apunte`) conserva el comportamiento actual, así que un error no empeora lo que hay hoy.
- **`qwen3:14b` lento.** Cubierto en §3.6.
- **Alcance grande para un sprint.** Si se alarga, el orden de corte es: §3.1, §3.3, §3.4 y
  §3.5 son imprescindibles para medir; §3.2 y §3.6 pueden quedar parciales.

## 9. Decisiones que el usuario aprueba con este documento

1. Retirar la señal por baja confianza y reemplazarla por la de §3.3.
2. Umbral inicial N = 4 menciones y tope de 3 lagunas por semana.
3. Tipos de nota de §3.2a, con heurísticas deterministas y sin LLM en el primer corte.
4. Fusión automática solo por plural; idioma y orden pasan por el veredicto del LLM.
5. Ciclos `PREREQUISITE_OF` degradados a `RELATED_TO`.
6. "Útil" = aceptada; las `pending` no cuentan.
7. Segunda ventana en local, 4 semanas, con revisión semanal.
