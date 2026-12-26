"""Demo de la señal de lagunas sobre el vault real (doc 16 §6), en modo lectura:
imprime los primeros candidatos con su evidencia. No guarda ninguna recomendación.

Uso: `uv run python scripts/preview_gaps.py [--limit 10]`
"""

from __future__ import annotations

import argparse
import asyncio

from kos_core.config import get_settings
from kos_core.storage import neo4j as neo4j_storage
from kos_core.storage import postgres as postgres_storage
from kos_core.storage.postgres import create_engine
from kos_workers.tasks.gap_candidates import gap_evidence, load_gaps


async def _preview(limit: int) -> None:
    settings = get_settings()
    engine = create_engine(settings)
    driver = neo4j_storage.create_driver(settings)
    try:
        candidates, notes = await load_gaps(driver, engine)
        print(f"{len(candidates)} candidatos en total\n")
        shown = 0
        for candidate in candidates:
            if shown >= limit:
                break
            seen = await postgres_storage.has_active_gap(engine, node_ids=candidate.node_ids)
            evidence = await gap_evidence(engine, candidate, notes)
            if seen or not evidence:
                continue
            shown += 1
            print(
                f"{shown}. {candidate.name} — {candidate.total} notas "
                f"({candidate.recent} en el último mes)"
            )
            for item in evidence[:2]:
                print(f"     · {item.title}: «{(item.quote or '')[:120]}»")
    finally:
        await driver.close()
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--limit", type=int, default=10)
    asyncio.run(_preview(parser.parse_args().limit))
