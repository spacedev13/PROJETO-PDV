"""add soft deletion marker to users

Revision ID: 0003_user_soft_delete
Revises: 0002_login_rate_limit
Create Date: 2026-11-21
"""

import sqlalchemy as sa
from alembic import op

revision = "0003_user_soft_delete"
down_revision = "0002_login_rate_limit"
branch_labels = None
depends_on = None


def upgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "deleted_at" not in columns:
        op.add_column("users", sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    columns = {column["name"] for column in sa.inspect(op.get_bind()).get_columns("users")}
    if "deleted_at" in columns:
        op.drop_column("users", "deleted_at")
