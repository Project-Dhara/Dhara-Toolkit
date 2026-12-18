"""Store matching working-set identity for skip-reload.

Revision ID: 015_nco_match_working_set
Revises: 014_catalogue_published
Create Date: 2026-12-17

Singleton row describing the catalogue currently copied into nco_2015_codes.
Host + database name only; never a DSN with credentials.

Revision id must stay ≤32 chars (alembic_version.version_num VARCHAR(32)).
"""
from __future__ import annotations

from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

revision: str = "015_nco_match_working_set"
down_revision: Union[str, None] = "014_catalogue_published"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    conn.execute(
        text(
            """
            CREATE TABLE IF NOT EXISTS nco_match_working_set (
                id SMALLINT PRIMARY KEY DEFAULT 1 CHECK (id = 1),
                standard_id INTEGER,
                content_hash TEXT,
                config_key TEXT,
                row_count INTEGER,
                db_host TEXT,
                db_name TEXT,
                updated_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            )
            """
        )
    )


def downgrade() -> None:
    conn = op.get_bind()
    conn.execute(text("DROP TABLE IF EXISTS nco_match_working_set"))
