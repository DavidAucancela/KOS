# ADR-0011 — La actividad se guarda aparte de los documentos y no sale del equipo

**Estado:** Aceptado
**Fecha:** 2026-12-30

## Contexto

[Doc 18](../18-actividad-diaria.md) agrega eventos de actividad: cuándo se usó la computadora y qué
commits se hicieron. Se consultan por fecha y duración, y la respuesta tiene que ser exacta. Lo que
entra como documento, en cambio, se fragmenta, pasa por el LLM, alimenta el grafo y las lagunas, y
se retira cuando deja de aparecer en su fuente. El registro de macOS olvida los eventos en días.

## Decisión

La actividad vive en su propia tabla (`activity_events`), con sus propias fuentes, que no
implementan `Connector`. No entra al grafo, a las lagunas ni a la memoria, no pasa por ningún LLM y
no se copia al despliegue gestionado.

## Alternativas consideradas

- **Una nota diaria generada e ingerida como documento** — reutiliza todo el pipeline, pero las
  cifras quedarían en manos de la búsqueda por texto y del LLM, y ensuciaría el grafo.
- **Un conector más** — el sync retiraría los eventos que macOS ya olvidó.
- **Memoria temporal (doc 04)** — decae con el tiempo y se copia al despliegue gestionado.

## Consecuencias

- Positivas: respuestas exactas y privadas; el grafo y la medición de v1.0 no se alteran.
- Negativas: la actividad no se cruza sola con las notas. Usarla para recomendar exige un diseño
  aparte (doc 18 §7).
- Si se revierte: hay que convertir los eventos a documentos y revisar qué puede salir del equipo.
