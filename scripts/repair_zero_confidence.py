"""Reparación rápida de la confianza sembrada en 0.0 por el extractor (Sprint 27).

El prompt de `s7_entities.py` pedía `"confidence": 0.0-1.0` como plantilla y el LLM
local copiaba el primer valor: cientos de entidades quedaron con `confidence = 0.0`
sin que eso midiera nada, y `gaps_by_prerequisite` las tomaba como las lagunas más
fuertes del vault (ver `docs/sprints/sprint-27-notas.md`).

Este script no recupera la confianza real (para eso hay que re-extraer las notas):
trata cada `0.0` de `source_confidences` como "valor ausente" y lo reemplaza por el
default neutro de `EntityCandidate` (0.5) -- lo mismo que habría pasado si el LLM
hubiera omitido el campo --, y recalcula `confidence` con la fórmula de doc 04 §5
(`max(source_confidences) + ALIAS_BOOST x (n - 1)`, tope 1.0). Nunca baja una
confianza: si el valor vigente ya es mayor, se conserva.

No toca nodos `Document` (estructurales, no vienen del LLM) ni nodos `locked`
(corrección manual, doc 02 §4 regla 5). Por defecto solo muestra lo que cambiaría;
`--apply` escribe y antes guarda un respaldo JSON con los valores anteriores.

Uso:
    uv run python scripts/repair_zero_confidence.py            # dry-run
    uv run python scripts/repair_zero_confidence.py --apply    # escribe + respaldo
"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import UTC, datetime
from pathlib import Path

from kos_core.confidence import ALIAS_BOOST
from kos_core.config import get_settings
from kos_core.storage import neo4j as neo4j_storage
from kos_core.storage.neo4j import GAP_CONFIDENCE_THRESHOLD as GAP_THRESHOLD

MISSING_CONFIDENCE_DEFAULT = 0.5  # mismo default que `EntityCandidate.confidence`

_AFFECTED_QUERY = (
    "MATCH (n) WHERE NOT n:Document AND NOT coalesce(n.locked, false) "
    "AND (any(c IN coalesce(n.source_confidences, []) WHERE c = 0.0) "
    "     OR (n.source_confidences IS NULL AND n.confidence = 0.0)) "
    "RETURN n.id AS id, n.name AS name, labels(n)[0] AS type, "
    "n.confidence AS confidence, n.sources AS sources, "
    "n.source_confidences AS source_confidences"
)

_UPDATE_QUERY = (
    "UNWIND $rows AS row MATCH (n {id: row.id}) WHERE NOT coalesce(n.locked, false) "
    "SET n.confidence = row.confidence, n.source_confidences = row.source_confidences"
)


def repaired(node: dict) -> dict:
    """Valores nuevos de un nodo afectado (función pura, sin I/O)."""
    old = node["source_confidences"]
    if old is None:
        n_sources = max(1, len(node["sources"] or []))
        source_confidences = [MISSING_CONFIDENCE_DEFAULT] * n_sources
    else:
        source_confidences = [MISSING_CONFIDENCE_DEFAULT if c == 0.0 else c for c in old]
    formula = min(1.0, max(source_confidences) + ALIAS_BOOST * (len(source_confidences) - 1))
    return {
        "id": node["id"],
        "confidence": round(max(formula, node["confidence"] or 0.0), 3),
        "source_confidences": source_confidences,
    }


async def _run(apply: bool, backup_dir: Path) -> None:
    driver = neo4j_storage.create_driver(get_settings())
    try:
        async with driver.session() as session:
            result = await session.run(_AFFECTED_QUERY)
            nodes = [dict(record) async for record in result]
        rows = [repaired(node) for node in nodes]
        changed = [
            (node, row)
            for node, row in zip(nodes, rows, strict=True)
            if row["confidence"] != round(node["confidence"] or 0.0, 3)
        ]
        below_before = sum(1 for node in nodes if (node["confidence"] or 0.0) < GAP_THRESHOLD)
        below_after = sum(1 for row in rows if row["confidence"] < GAP_THRESHOLD)
        print(f"Nodos con algún 0.0 en source_confidences: {len(nodes)}")
        print(f"Nodos cuya confidence cambia: {len(changed)}")
        print(f"Bajo el umbral de lagunas ({GAP_THRESHOLD}): {below_before} -> {below_after}")
        for node, row in changed[:15]:
            before = node["confidence"] or 0.0
            print(f"  {node['type']:<12} {node['name']!r}: {before:.2f} -> {row['confidence']}")
        if len(changed) > 15:
            print(f"  … y {len(changed) - 15} más")
        if not apply:
            print("Dry-run: no se escribió nada. Usar --apply para aplicar.")
            return
        backup_dir.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
        backup = backup_dir / f"repair_zero_confidence_{stamp}.json"
        backup.write_text(json.dumps(nodes, ensure_ascii=False, indent=2))
        print(f"Respaldo: {backup}")
        async with driver.session() as session:
            await session.run(_UPDATE_QUERY, {"rows": rows})
        print(f"Actualizados: {len(rows)}")
    finally:
        await driver.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--apply", action="store_true", help="escribe en Neo4j (por defecto dry-run)"
    )
    parser.add_argument("--backup-dir", type=Path, default=Path("backups"))
    args = parser.parse_args()
    asyncio.run(_run(args.apply, args.backup_dir))


if __name__ == "__main__":
    main()
