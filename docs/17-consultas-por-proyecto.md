# 17 — Consultas por proyecto: primero el README o Index

**Estado:** 🟡 Borrador (2026-12-26). Sin implementar: requiere aprobación.

**Relación con otros documentos:** extiende la búsqueda híbrida de
[doc 06](06-apis-y-contratos.md) y reutiliza la regla de "nota de carpeta" de
[doc 16](16-calidad-del-recomendador.md) §3.3.

## 1. Por qué

El `README` o `Index` de una carpeta suele ser el resumen del proyecto. Hoy la búsqueda no lo
distingue: compite con cualquier otra nota. Puede aparecer si su título coincide con la consulta,
pero nada lo garantiza.

## 2. Comportamiento propuesto

1. Si la consulta nombra un tema cuya carpeta tiene `README` o `Index`, los fragmentos de esa nota
   van **primero** en la evidencia.
2. El resto de resultados sigue igual, a continuación. No se filtra nada.
3. Sin coincidencia, la búsqueda no cambia.

"Nombra" significa que el nombre de la carpeta aparece como palabra completa en la consulta, sin
distinguir mayúsculas, acentos ni guiones.

## 3. Cómo se haría

- En `kos_core.storage.search`, dentro de `retrieve`, para que `/v1/query` y la herramienta
  `vector.search` se comporten igual.
- La regla se basa en la ruta (`source_id`) y no en un conector concreto (ADR-0001).
- Como máximo 2 fragmentos de la nota de carpeta, para no desplazar el detalle.

## 4. Cómo se comprueba

Antes de implementarlo, anotar 5 preguntas reales sobre proyectos y qué devuelven hoy. Se da por
bueno si después el resumen del proyecto aparece primero en esas preguntas y las consultas sin
proyecto devuelven lo mismo que antes.

## 5. Fuera de alcance

Generar o actualizar esos `README`, y los índices generales del vault (portada o listados).
