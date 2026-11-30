"""add NFC-e readiness data without activating fiscal transmission

Revision ID: 0011_postgresql_fiscal_readiness
Revises: 0010_postgresql_backup_metadata
Create Date: 2026-11-30
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0011_postgresql_fiscal_readiness"
down_revision = "0010_postgresql_backup_metadata"
branch_labels = None
depends_on = None


def upgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    additions = (
        ("ncm", sa.String(length=8), True, None),
        ("cfop", sa.String(length=4), True, None),
        ("cst_csosn", sa.String(length=3), True, None),
        ("fiscal_origin", sa.String(length=1), False, "0"),
        ("fiscal_unit", sa.String(length=6), False, "UN"),
        ("cest", sa.String(length=7), True, None),
    )
    for name, column_type, nullable, default in additions:
        if name not in product_columns:
            op.add_column(
                "products",
                sa.Column(name, column_type, nullable=nullable, server_default=default),
            )

    tables = set(inspector.get_table_names())
    if "fiscal_settings" not in tables:
        op.create_table(
            "fiscal_settings",
            sa.Column("id", sa.String(length=40), primary_key=True),
            sa.Column("restaurant_id", sa.String(length=40), nullable=False),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column(
                "environment",
                sa.String(length=20),
                nullable=False,
                server_default="HOMOLOGACAO",
            ),
            sa.Column("state_code", sa.String(length=2), nullable=False, server_default="CE"),
            sa.Column("cnpj", sa.String(length=14)),
            sa.Column("state_registration", sa.String(length=20)),
            sa.Column("legal_name", sa.String(length=120)),
            sa.Column("trade_name", sa.String(length=120)),
            sa.Column("municipality_code", sa.String(length=7)),
            sa.Column("address_json", sa.JSON(), nullable=False, server_default="{}"),
            sa.Column("tax_regime", sa.String(length=4)),
            sa.Column("series", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("next_number", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.ForeignKeyConstraint(["restaurant_id"], ["restaurants.id"], ondelete="RESTRICT"),
            sa.UniqueConstraint("restaurant_id", name="uq_fiscal_settings_restaurant"),
        )
    if "fiscal_documents" not in tables:
        op.create_table(
            "fiscal_documents",
            sa.Column("id", sa.String(length=40), primary_key=True),
            sa.Column("restaurant_id", sa.String(length=40), nullable=False),
            sa.Column("session_id", sa.String(length=40), nullable=False),
            sa.Column("environment", sa.String(length=20), nullable=False),
            sa.Column("series", sa.Integer(), nullable=False),
            sa.Column("number", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(length=24), nullable=False, server_default="DRAFT"),
            sa.Column("total_cents", sa.Integer(), nullable=False),
            sa.Column("access_key", sa.String(length=44)),
            sa.Column("authorization_protocol", sa.String(length=30)),
            sa.Column("xml_unsigned", sa.Text(), nullable=False),
            sa.Column("xml_authorized", sa.Text()),
            sa.Column("cancellation_reason", sa.String(length=255)),
            sa.Column("cancellation_protocol", sa.String(length=30)),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("authorized_at", sa.DateTime(timezone=True)),
            sa.Column("cancelled_at", sa.DateTime(timezone=True)),
            sa.ForeignKeyConstraint(["restaurant_id"], ["restaurants.id"], ondelete="RESTRICT"),
            sa.ForeignKeyConstraint(["session_id"], ["table_sessions.id"], ondelete="RESTRICT"),
            sa.UniqueConstraint("restaurant_id", "series", "number", name="uq_nfce_series_number"),
            sa.UniqueConstraint("session_id", name="uq_nfce_session"),
        )
        op.create_index("ix_fiscal_documents_status", "fiscal_documents", ["status"])


def downgrade() -> None:
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "fiscal_documents" in tables:
        op.drop_table("fiscal_documents")
    if "fiscal_settings" in tables:
        op.drop_table("fiscal_settings")
    product_columns = {column["name"] for column in inspector.get_columns("products")}
    for column in ("cest", "fiscal_unit", "fiscal_origin", "cst_csosn", "cfop", "ncm"):
        if column in product_columns:
            op.drop_column("products", column)
