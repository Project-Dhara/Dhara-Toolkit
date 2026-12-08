"""Track which review revision each persisted pdf_tables row was composed from.

Revision ID: 012_pdf_tables_cache_rev
Revises: 011_hierarchy_nodes
Create Date: 2026-12-07

Additive only — nullable column; existing rows stay NULL (never synced).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "012_pdf_tables_cache_rev"
down_revision: Union[str, None] = "011_hierarchy_nodes"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text("ALTER TABLE pdf_tables ADD COLUMN IF NOT EXISTS cache_rev INTEGER")
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("ALTER TABLE pdf_tables DROP COLUMN IF EXISTS cache_rev"))
