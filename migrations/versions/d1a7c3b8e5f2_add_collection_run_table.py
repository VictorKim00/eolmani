"""add collection_run table

Revision ID: d1a7c3b8e5f2
Revises: c9d3e1f7a2b5
Create Date: 2026-12-04 00:00:00.000000

"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d1a7c3b8e5f2"
down_revision: Union[str, None] = "c9d3e1f7a2b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "collection_run",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ok", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("trigger", sa.String(length=20), nullable=False, server_default="schedule"),
        sa.Column("national_saved", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("regional_saved", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("error", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_collection_run_ok_started", "collection_run", ["ok", "started_at"])


def downgrade() -> None:
    op.drop_index("ix_collection_run_ok_started", table_name="collection_run")
    op.drop_table("collection_run")
