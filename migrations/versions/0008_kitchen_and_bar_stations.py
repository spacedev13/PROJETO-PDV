"""standardize kitchen station and add bar

Revision ID: 0008_kitchen_and_bar_stations
Revises: 0007_devices_backups_and_product_printers
Create Date: 2026-11-23
"""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from alembic import op

revision = "0008_kitchen_and_bar_stations"
down_revision = "0007_devices_backups_and_product_printers"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    stations = sa.table(
        "kitchen_stations",
        sa.column("id", sa.String),
        sa.column("restaurant_id", sa.String),
        sa.column("code", sa.String),
        sa.column("name", sa.String),
        sa.column("active", sa.Boolean),
    )
    restaurants = bind.execute(sa.text("SELECT id FROM restaurants")).scalars().all()
    for restaurant_id in restaurants:
        rows = bind.execute(
            sa.select(stations.c.id, stations.c.code).where(
                stations.c.restaurant_id == restaurant_id
            )
        ).all()
        codes = {code for _, code in rows}
        if "COZINHA" not in codes and "EXPEDICAO" in codes:
            bind.execute(
                stations.update()
                .where(
                    stations.c.restaurant_id == restaurant_id,
                    stations.c.code == "EXPEDICAO",
                )
                .values(code="COZINHA", name="Cozinha")
            )
            codes.remove("EXPEDICAO")
            codes.add("COZINHA")
        if "BAR" not in codes:
            bind.execute(
                stations.insert().values(
                    id=f"stn_{uuid.uuid4().hex[:24]}",
                    restaurant_id=restaurant_id,
                    code="BAR",
                    name="Bar",
                    active=True,
                )
            )


def downgrade() -> None:
    # Dados operacionais de setor não são removidos automaticamente no rollback.
    pass
