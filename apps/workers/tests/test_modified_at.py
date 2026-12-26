"""La fecha de modificación usa la del archivo, no solo la escrita en la nota."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from kos_core.schemas import RawDocument
from kos_workers.pipeline.base import bootstrap
from kos_workers.pipeline.s2_metadata import extract_metadata


@pytest.mark.parametrize(
    ("frontmatter", "file_date", "expected"),
    [
        ({}, "2026-12-01T10:00:00+00:00", datetime(2026, 12, 1, 10, tzinfo=UTC)),
        ({"updated": "2026-04-27"}, "2026-12-01T10:00:00+00:00",
         datetime(2026, 12, 1, 10, tzinfo=UTC)),
        ({"updated": "2026-12-20"}, "2026-12-01T10:00:00+00:00",
         datetime(2026, 12, 20)),  # la escrita en la nota, sin zona
    ],
)  # fmt: skip
def test_modified_at(frontmatter: dict[str, str], file_date: str, expected: datetime) -> None:
    raw = RawDocument(
        source_id="nota.md",
        connector="obsidian",
        content="texto",
        mime_type="text/markdown",
        source_metadata={"frontmatter": frontmatter, "file_modified_at": file_date},
        fetched_at=datetime.now(UTC),
    )
    assert extract_metadata(bootstrap(raw)).modified_at == expected
