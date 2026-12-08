"""Hierarchy nodes + persisted validation report on classification standards.

Revision ID: 011_hierarchy_nodes
Revises: 010_taxonomy_versions_headers
Create Date: 2026-12-04

Additive only. Revision id kept <= 32 chars (alembic_version.version_num).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "011_hierarchy_nodes"
down_revision: Union[str, None] = "010_taxonomy_versions_headers"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text(
            """
            ALTER TABLE classification_standards
            ADD COLUMN IF NOT EXISTS config_key TEXT,
            ADD COLUMN IF NOT EXISTS validation_report JSONB,
            ADD COLUMN IF NOT EXISTS activation_blocked BOOLEAN NOT NULL DEFAULT FALSE
            """
        )
    )
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS classification_standard_hierarchy_nodes (
                id            SERIAL PRIMARY KEY,
                standard_id   INTEGER NOT NULL
                                  REFERENCES classification_standards(id) ON DELETE CASCADE,
                level         TEXT NOT NULL,
                code          TEXT NOT NULL,
                title         TEXT NOT NULL,
                parent_level  TEXT,
                parent_code   TEXT,
                UNIQUE (standard_id, level, code)
            )
            """
        )
    )
    # Application-level parent resolution uses (standard_id, parent_level, parent_code).
    # Partial composite self-FK is awkward in Postgres when parents are nullable;
    # uniqueness on the referenced triple is enough for unambiguous lookups.
    conn.execute(
        text(
            """
            CREATE INDEX IF NOT EXISTS idx_class_hier_nodes_parent
                ON classification_standard_hierarchy_nodes
                (standard_id, parent_level, parent_code)
            """
        )
    )
    conn.execute(
        text(
            """
            CREATE INDEX IF NOT EXISTS idx_class_hier_nodes_standard
                ON classification_standard_hierarchy_nodes (standard_id)
            """
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP TABLE IF EXISTS classification_standard_hierarchy_nodes"))
    conn.execute(
        text(
            """
            ALTER TABLE classification_standards
            DROP COLUMN IF EXISTS config_key,
            DROP COLUMN IF EXISTS validation_report,
            DROP COLUMN IF EXISTS activation_blocked
            """
        )
    )
