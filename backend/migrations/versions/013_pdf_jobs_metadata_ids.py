"""Record which catalogue metadata groups each upload job was pushed into.

Revision ID: 013_pdf_jobs_metadata_ids
Revises: 012_pdf_tables_cache_rev
Create Date: 2026-12-07

Additive only — nullable column; existing jobs stay NULL (resolved from
their pushed datasets instead).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "013_pdf_jobs_metadata_ids"
down_revision: Union[str, None] = "012_pdf_tables_cache_rev"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text("ALTER TABLE pdf_jobs ADD COLUMN IF NOT EXISTS metadata_ids JSONB")
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("ALTER TABLE pdf_jobs DROP COLUMN IF EXISTS metadata_ids"))
