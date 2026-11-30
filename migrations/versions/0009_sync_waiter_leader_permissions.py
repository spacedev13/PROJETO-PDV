"""sync waiter leader permissions with waiter profile

Revision ID: 0009_sync_waiter_leader_permissions
Revises: 0008_kitchen_and_bar_stations
Create Date: 2026-11-23
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0009_sync_waiter_leader_permissions"
down_revision = "0008_kitchen_and_bar_stations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    roles = sa.table(
        "roles",
        sa.column("id", sa.String),
        sa.column("restaurant_id", sa.String),
        sa.column("code", sa.String),
        sa.column("permissions", sa.JSON),
    )
    waiters = bind.execute(
        sa.select(roles.c.id, roles.c.permissions).where(roles.c.code == "waiter")
    ).all()
    for waiter_id, waiter_permissions in waiters:
        permissions = sorted({*(waiter_permissions or []), "products:read"})
        bind.execute(roles.update().where(roles.c.id == waiter_id).values(permissions=permissions))

    kitchens = bind.execute(
        sa.select(roles.c.id, roles.c.permissions).where(roles.c.code == "kitchen")
    ).all()
    for kitchen_id, kitchen_permissions in kitchens:
        permissions = sorted({*(kitchen_permissions or []), "products:read"})
        bind.execute(roles.update().where(roles.c.id == kitchen_id).values(permissions=permissions))

    leaders = bind.execute(
        sa.select(roles.c.id, roles.c.restaurant_id).where(roles.c.code == "waiter_leader")
    ).all()
    for leader_id, restaurant_id in leaders:
        waiter_permissions = bind.execute(
            sa.select(roles.c.permissions).where(
                roles.c.restaurant_id == restaurant_id,
                roles.c.code == "waiter",
            )
        ).scalar_one_or_none()
        if waiter_permissions is None:
            continue
        permissions = sorted({*waiter_permissions, "orders:cancel"})
        bind.execute(roles.update().where(roles.c.id == leader_id).values(permissions=permissions))


def downgrade() -> None:
    # A remoção de permissões de um perfil ativo não é segura no downgrade.
    pass
