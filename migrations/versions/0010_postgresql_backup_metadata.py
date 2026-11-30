"""record the database engine used by each backup

Revision ID: 0010_postgresql_backup_metadata
Revises: 0009_sync_waiter_leader_permissions
Create Date: 2026-11-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0010_postgresql_backup_metadata"
down_revision = "0009_sync_waiter_leader_permissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("backup_records")}
    if "database_engine" not in columns:
        op.add_column(
            "backup_records",
            sa.Column(
                "database_engine", sa.String(length=20), nullable=False, server_default="sqlite"
            ),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("backup_records")}
    if "database_engine" in columns:
        op.drop_column("backup_records", "database_engine")
