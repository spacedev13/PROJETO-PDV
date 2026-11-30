"""devices, backups and product printer routing

Revision ID: 0007_devices_backups_and_product_printers
Revises: 0006_restrict_item_cancellation_to_waiter_leader
Create Date: 2026-11-22
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0007_devices_backups_and_product_printers"
down_revision = "0006_restrict_item_cancellation_to_waiter_leader"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # SQLite adiciona esta coluna nullable sem recriar products. A validação da
    # referência ocorre na camada de domínio; recriar a tabela antiga quebra
    # seu ordenamento de colunas em instalações já atualizadas.
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    if "printer_id" not in product_columns:
        op.add_column("products", sa.Column("printer_id", sa.String(length=40), nullable=True))
    tables = set(inspector.get_table_names())
    if "allowed_devices" not in tables:
        op.create_table(
            "allowed_devices",
            sa.Column("id", sa.String(length=40), primary_key=True),
            sa.Column(
                "restaurant_id",
                sa.String(length=40),
                sa.ForeignKey("restaurants.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("label", sa.String(length=80), nullable=False),
            sa.Column("ip_address", sa.String(length=45), nullable=False),
            sa.Column("active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.UniqueConstraint("restaurant_id", "ip_address", name="uq_allowed_device_ip"),
        )
    if "backup_records" not in tables:
        op.create_table(
            "backup_records",
            sa.Column("id", sa.String(length=40), primary_key=True),
            sa.Column(
                "restaurant_id",
                sa.String(length=40),
                sa.ForeignKey("restaurants.id", ondelete="RESTRICT"),
                nullable=False,
            ),
            sa.Column("database_file", sa.String(length=255), nullable=False),
            sa.Column("manifest_file", sa.String(length=255), nullable=False),
            sa.Column("sha256", sa.String(length=64), nullable=False),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "backup_records" in tables:
        op.drop_table("backup_records")
    if "allowed_devices" in tables:
        op.drop_table("allowed_devices")
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    if "printer_id" in product_columns:
        op.drop_column("products", "printer_id")
