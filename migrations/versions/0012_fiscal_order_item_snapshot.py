"""freeze fiscal identity with each sold item

Revision ID: 0012_fiscal_order_item_snapshot
Revises: 0011_postgresql_fiscal_readiness
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0012_fiscal_order_item_snapshot"
down_revision = "0011_postgresql_fiscal_readiness"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("order_items")}
    if "fiscal_snapshot_json" not in columns:
        op.add_column(
            "order_items",
            sa.Column(
                "fiscal_snapshot_json",
                sa.JSON(),
                nullable=False,
                server_default="{}",
            ),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    columns = {column["name"] for column in inspector.get_columns("order_items")}
    if "fiscal_snapshot_json" in columns:
        op.drop_column("order_items", "fiscal_snapshot_json")
