"""grant table closing permission to operational roles

Revision ID: 0004_waiter_table_close_permission
Revises: 0003_user_soft_delete
Create Date: 2026-11-22
"""

import json

from alembic import op
from sqlalchemy import text

revision = "0004_waiter_table_close_permission"
down_revision = "0003_user_soft_delete"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        text("SELECT id, permissions FROM roles WHERE code IN ('manager', 'waiter')")
    )
    for role_id, stored_permissions in rows:
        permissions = (
            json.loads(stored_permissions)
            if isinstance(stored_permissions, str)
            else list(stored_permissions)
        )
        if "tables:close" not in permissions:
            permissions.append("tables:close")
            bind.execute(
                text("UPDATE roles SET permissions = :permissions WHERE id = :role_id"),
                {"permissions": json.dumps(sorted(permissions)), "role_id": role_id},
            )


def downgrade() -> None:
    bind = op.get_bind()
    rows = bind.execute(
        text("SELECT id, permissions FROM roles WHERE code = 'waiter'")
    )
    for role_id, stored_permissions in rows:
        permissions = (
            json.loads(stored_permissions)
            if isinstance(stored_permissions, str)
            else list(stored_permissions)
        )
        if "tables:close" in permissions:
            permissions.remove("tables:close")
            bind.execute(
                text("UPDATE roles SET permissions = :permissions WHERE id = :role_id"),
                {"permissions": json.dumps(permissions), "role_id": role_id},
            )
