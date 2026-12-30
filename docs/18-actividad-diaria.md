# 18 — Actividad diaria: qué hice, cuánto tiempo y qué queda pendiente

**Estado:** 🟢 Entrega 1 aprobada e implementada (2026-12-30), en prueba de 7 días (§6). Las demás
entregas requieren su propia aprobación.

**Relación con otros documentos:** agrega un caso de uso a [doc 00](00-vision-y-objetivos.md) §5,
una ruta a [doc 06](06-apis-y-contratos.md) y material nuevo para el Recomendador
([doc 11](11-recomendador-e-inteligencia-proactiva.md)). No cambia la ingesta de
[doc 05](05-ingesta-y-actualizacion.md).

## 1. Por qué

KOS solo aprende de lo que se escribe en el vault, y el trabajo diario ya no pasa por ahí. Medición
del 2026-12-30, último mes: **3 notas** tocadas, frente a unos **95 commits** propios (sin merges ni
clones repetidos) y **57 sesiones** de Claude Code. Sin material nuevo, el Recomendador se queda sin candidatos (con el
enfoque actual queda 1) y la segunda ventana de v1.0 no puede cumplirse.

El usuario quiere preguntar cosas como: ¿a qué hora empecé hoy?, ¿cuánto tiempo estuve en la
computadora?, ¿en qué trabajé esta semana?, ¿qué me quedó pendiente?

## 2. Idea central: actividad no es conocimiento

Un documento se busca por su texto. La actividad se consulta por **fecha y duración**, y la
respuesta tiene que ser exacta. Por eso va aparte:

| | Conocimiento (existe) | Actividad (nuevo) |
|---|---|---|
| Unidad | Documento y fragmentos | Evento con inicio y fin |
| Consulta | Búsqueda híbrida y grafo | Filtro por fecha, tipo y proyecto |
| Pasa por el LLM al entrar | Sí | **No** |
| Entra al grafo y a las lagunas | Sí | **No** |

No se reutiliza la interfaz `Connector`: su sync retira lo que deja de aparecer en la fuente, y el
registro de macOS olvida los eventos a los pocos días.

## 3. Entregas

| # | Qué agrega | Permisos |
|---|---|---|
| **1** | Commits y tiempo de pantalla → resumen diario | Ninguno (una tarea de macOS) |
| 2 | Pendientes (Recordatorios de Apple) y calendario | Permiso de macOS |
| 3 | Aprendizajes de las sesiones de Claude Code | Filtro de secretos previo |
| 4 | Tiempo por aplicación (ActivityWatch) | Instalar la app |
| 5 | Correo | Documento propio |

**Este documento solo cubre la entrega 1.** Las demás se detallan al llegar a ellas.

### Pendientes: propuesta para la entrega 2

Hoy están repartidos entre Recordatorios y hojas de papel. Propuesta: **Recordatorios como único
lugar** donde vive un pendiente. Ya está en el teléfono y el Mac, y acepta dictado por voz. El
papel sigue sirviendo para pensar; al final del día, lo que quede abierto se dicta a Recordatorios.
KOS solo lee: no crea ni completa pendientes.

## 4. Entrega 1

### 4.1 Datos

Esquema `ActivityEvent` en `kos_core.schemas` y tabla `activity_events` en Postgres (con RLS, como
las demás desde la migración 0017):

| Campo | Ejemplo |
|---|---|
| `event_id` | estable, derivado de fuente + identificador original |
| `source`, `kind` | `git` / `commit`, `macos` / `screen` |
| `started_at`, `ended_at` | con zona horaria; `ended_at` vacío en un commit |
| `project` | nombre del repo, o vacío |
| `title` | mensaje del commit |
| `estimated` | `true` si el fin se dedujo |

Volver a capturar el mismo día no duplica nada.

### 4.2 Captura

- **Commits:** los del usuario, en los repos bajo las carpetas configuradas
  (`KOS_ACTIVITY_REPOS`). El proyecto es el nombre del remoto y el identificador combina proyecto,
  fecha y mensaje: un segundo clon o un rebase no duplican un commit, cosa que el hash no evita.
  No cuentan los merges ni los stash.
- **Pantalla:** eventos de encendido y apagado de `pmset -g log`.

El registro de macOS guarda alrededor de una semana, y KOS puede pasar días apagado. Por eso la
captura de pantalla es un script pequeño que macOS ejecuta cada hora (`launchd`) y que escribe en
`~/.kos/activity`, sin necesitar Docker. KOS lo importa cada 15 minutos mientras corre.

Los commits **no** pasan por esa tarea: macOS impide que un proceso en segundo plano lea
`~/Documents` sin un permiso especial, y como el historial de git no caduca, basta con leerlo al
importar.

### 4.3 Reglas de cálculo

Salen de probar un prototipo con el registro real:

- **El día va de 04:00 a 04:00**, para que trabajar de madrugada cuente en el día anterior.
- **Inicio del día** = primer encendido después de las 04:00. Es la hora en que se empieza a usar
  la computadora, **no la hora de levantarse**; el resumen lo dice así.
- **Se ignoran los despertares automáticos** del Mac, que ocurren muchas veces cada noche.
- **Un encendido sin apagado** (batería agotada) se cierra en la última señal del registro antes del
  reinicio y se marca "aproximado". Sin esta regla, el prototipo dio un tramo de más de 40 horas.
- **Un tramo que cruza las 04:00** se reparte entre los dos días.
- **Pantalla encendida no es lo mismo que estar delante.** Un proceso largo la mantiene encendida.
  El resumen habla de "pantalla encendida"; el tiempo real llega con la entrega 4.

### 4.4 Resumen diario

Se calcula con código, **sin LLM**, para que ninguna cifra sea inventada:

> Martes 2026-03-10. Primer uso de la computadora: 08:30. Último: 20:10. Pantalla encendida:
> 9 h 40 min. Proyectos: atlas (2 commits), boreal (1 commit).

Se consulta de dos formas:
- `GET /v1/activity/daily?date=AAAA-MM-DD`
- En el chat: "¿a qué hora empecé hoy?", "¿en qué trabajé esta semana?", "¿qué hice el lunes?".

**Cambio respecto al borrador (2026-12-30).** El borrador proponía una herramienta MCP en el
catálogo del Planner. Se construyó y se probó con datos reales: `llama3.2` **no respondió ninguna de
5 preguntas** (elegía mal el agente o inventaba el periodo). En su lugar, el chat reconoce estas
preguntas por reglas, como ya hace con las de plantillas (`activity_service.py`), y responde con el
resumen calculado: las 5 salen bien y en milisegundos. Lo que no reconoce sigue al Planner de
siempre.

Cada día citado es evidencia (`source_id = activity/AAAA-MM-DD`), y los eventos que la respaldan se
ven en `GET /v1/activity/daily` (regla 4 del proyecto).
No se escribe nada en el vault (regla 7).

## 5. Privacidad

- **Todo queda en el Mac.** `activity_events` no se copia a Supabase y la captura no existe en
  Railway.
- Ningún LLM ve la actividad, ni local ni remoto, y no hay herramienta MCP que la exponga.
- Las respuestas del chat sobre actividad **no se guardan como memoria**: la memoria sí se copia al
  despliegue gestionado.
- Desactivada por defecto (`KOS_ACTIVITY_ENABLED`). `scripts/activity.py forget` borra un rango de
  fechas y evita que se vuelva a importar.
- Nunca se capturan teclas, capturas de pantalla ni el contenido de las ventanas.

## 6. Cómo se comprueba

- Pruebas de cada regla de §4.3 con registros de ejemplo: madrugada, batería agotada, despertares
  automáticos y repos clonados dos veces.
- **Prueba real de 7 días seguidos.** El usuario revisa cada resumen. Se da por buena si la primera
  actividad y los proyectos son correctos en al menos 6 de los 7, y si le resulta útil.

Si a los 7 días no lo consulta, no se construye la entrega 2 sin revisar antes la idea.

## 7. Efecto en v1.0

La segunda ventana de medición (doc 16 §7) **espera** a que la entrega 1 esté probada. Usar la
actividad para recomendar ("este proyecto tuvo 40 commits y su nota no cambió") cambia la señal del
Recomendador y va en un documento aparte.

## 8. Riesgos

- **Vigilancia que no aporta.** Un número de horas no ayuda por sí solo. La prueba de 7 días existe
  para descubrirlo pronto.
- **Formato de `pmset` sin garantía.** Puede cambiar con macOS. Si no se reconoce ningún evento, la
  captura avisa en vez de reportar cero horas.
- **Más alcance con v1.0 abierta.** Se limita aprobando una entrega a la vez.

## 9. Decisiones aprobadas (2026-12-30)

1. Agregar a doc 00 §5 el caso de uso "Actividad y pendientes".
2. Guardar la actividad aparte de los documentos, fuera del grafo y de las lagunas 
   ([ADR-0011](adr/0011-actividad-aparte-de-los-documentos.md)).
3. Captura de pantalla por `launchd` cada hora, independiente de que KOS esté encendido.
4. Día de 04:00 a 04:00 y resumen calculado sin LLM.
5. Los datos no salen del Mac.
6. La ventana de v1.0 espera a la entrega 1.
