"""add dynamic checks and the waiter leader role

Revision ID: 0005_dynamic_checks_and_waiter_leader
Revises: 0004_waiter_table_close_permission
Create Date: 2026-11-22
"""

import json
import uuid

from alembic import op
from sqlalchemy import inspect, text

revision = "0005_dynamic_checks_and_waiter_leader"
down_revision = "0004_waiter_table_close_permission"
branch_labels = None
depends_on = None


WAITER_LEADER_PERMISSIONS = [
    "products:read",
    "tables:view",
    "tables:open",
    "tables:assign",
    "tables:transfer",
    "tables:close",
    "orders:create",
    "orders:view",
    "orders:cancel",
    "orders:deliver",
]


def upgrade() -> None:
    bind = op.get_bind()
    columns = {column["name"] for column in inspect(bind).get_columns("dining_tables")}
    if "is_dynamic" not in columns:
        op.execute("ALTER TABLE dining_tables ADD COLUMN is_dynamic BOOLEAN NOT NULL DEFAULT 0")

    restaurant_ids = bind.execute(text("SELECT id FROM restaurants")).scalars()
    for restaurant_id in restaurant_ids:
        exists = bind.execute(
            text(
                "SELECT 1 FROM roles WHERE restaurant_id = :restaurant_id "
                "AND code = 'waiter_leader'"
            ),
            {"restaurant_id": restaurant_id},
        ).scalar()
        if not exists:
            bind.execute(
                text(
                    "INSERT INTO roles (id, restaurant_id, code, name, permissions, "
                    "station_id, active) "
                    "VALUES (:id, :restaurant_id, 'waiter_leader', :name, :permissions, NULL, 1)"
                ),
                {
                    "id": f"rol_{uuid.uuid4().hex}",
                    "restaurant_id": restaurant_id,
                    "name": "Garçom Líder",
                    "permissions": json.dumps(WAITER_LEADER_PERMISSIONS),
                },
            )


def downgrade() -> None:
    bind = op.get_bind()
    bind.execute(text("DELETE FROM roles WHERE code = 'waiter_leader'"))
