"""Soft draft flag: hide metadata groups from Catalogue until Console Publish.

Revision ID: 014_catalogue_published
Revises: 013_pdf_jobs_metadata_ids
Create Date: 2026-12-09

Additive: boolean catalogue_published. Existing rows backfilled to true so
current Catalogue releases stay visible. New Metadata Save pushes write false.

Revision id must stay ≤32 chars (alembic_version.version_num VARCHAR(32)).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "014_catalogue_published"
down_revision: Union[str, None] = "013_pdf_jobs_metadata_ids"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text(
            """
            ALTER TABLE metadata_groups
              ADD COLUMN IF NOT EXISTS catalogue_published BOOLEAN NOT NULL DEFAULT false
            """
        )
    )
    # Preserve existing Catalogue listings (created before draft semantics).
    conn.execute(
        text(
            """
            UPDATE metadata_groups
               SET catalogue_published = true
             WHERE catalogue_published IS DISTINCT FROM true
            """
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text("ALTER TABLE metadata_groups DROP COLUMN IF EXISTS catalogue_published")
    )
