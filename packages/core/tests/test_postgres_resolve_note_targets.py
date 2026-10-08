"""`resolve_note_targets` (doc 12 §10.4.2) contra Postgres real.

Bug real (2026-10-07): `[[Universidad MOC]]` no resolvía a `_MOCs/Universidad MOC.md`
porque su `title` es "🎓 Universidad — MOC" (no el stem) y el `source_id` lleva
carpeta: 254 wikilinks colgantes en el vault real. Requiere Postgres real
(`make up`); corre solo con `-m integration`.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from sqlalchemy import delete, insert

from kos_core.config import get_settings
from kos_core.storage.postgres import (
    create_engine,
    documents_table,
    resolve_note_targets,
    sources_table,
)

pytestmark = pytest.mark.integration

_CONNECTOR = "test-connector-resolve"


async def test_resolve_note_targets_por_nombre_de_archivo_y_ambiguo_no_resuelve() -> None:
    engine = create_engine(get_settings())
    source_uuid = uuid.uuid4()
    moc, plain, dup_a, dup_b = (uuid.uuid4() for _ in range(4))
    try:
        async with engine.begin() as conn:
            await conn.execute(
                insert(sources_table).values(
                    source_uuid=source_uuid, name="test-source-resolve", connector=_CONNECTOR
                )
            )
            for doc_id, source_id, title in (
                (moc, "_MOCs/Universidad MOC.md", "🎓 Universidad — MOC"),
                (plain, "Docker.md", "Docker"),
                (dup_a, "a/Notas.md", "Notas"),
                (dup_b, "b/Notas.md", "Notas"),
            ):
                await conn.execute(
                    insert(documents_table).values(
                        doc_id=doc_id,
                        source_uuid=source_uuid,
                        connector=_CONNECTOR,
                        source_id=source_id,
                        title=title,
                        content_hash="hash",
                        fetched_at=datetime.now(UTC),
                    )
                )

        resolved = await resolve_note_targets(
            engine,
            connector=_CONNECTOR,
            targets=["Universidad MOC", "_MOCs/Universidad MOC", "Docker", "Notas", "Nada"],
        )

        assert resolved["Universidad MOC"]["doc_id"] == moc
        assert resolved["_MOCs/Universidad MOC"]["doc_id"] == moc
        assert resolved["Docker"]["doc_id"] == plain
        assert "Notas" not in resolved  # ambiguo: dos archivos con el mismo nombre
        assert "Nada" not in resolved
    finally:
        async with engine.begin() as conn:
            await conn.execute(
                delete(documents_table).where(documents_table.c.source_uuid == source_uuid)
            )
            await conn.execute(
                delete(sources_table).where(sources_table.c.source_uuid == source_uuid)
            )
        await engine.dispose()
