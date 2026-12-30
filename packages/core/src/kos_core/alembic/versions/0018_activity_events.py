"""Tabla activity_events: qué se hizo cada día y cuándo (doc 18, ADR-0011).

Aparte de `documents` a propósito: no pasa por el LLM, no entra al grafo y no se
copia al despliegue gestionado. RLS activa como en el resto (ver 0017).

Revision ID: 0018
Revises: 0017
Create Date: 2026-12-30

"""

import sqlalchemy as sa
from alembic import op

revision: str = "0018"
down_revision: str | None = "0017"
branch_labels: str | None = None
depends_on: str | None = None


def upgrade() -> None:
    op.create_table(
        "activity_events",
        sa.Column("event_id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("project", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("estimated", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index("ix_activity_events_started_at", "activity_events", ["started_at"])
    op.execute("ALTER TABLE public.activity_events ENABLE ROW LEVEL SECURITY")


def downgrade() -> None:
    op.drop_index("ix_activity_events_started_at", table_name="activity_events")
    op.drop_table("activity_events")
