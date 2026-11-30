"""restrict item cancellation to waiter leader

Revision ID: 0006_restrict_item_cancellation_to_waiter_leader
Revises: 0005_dynamic_checks_and_waiter_leader
Create Date: 2026-11-22
"""

import json

from alembic import op
from sqlalchemy import text

revision = "0006_restrict_item_cancellation_to_waiter_leader"
down_revision = "0005_dynamic_checks_and_waiter_leader"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    manager_roles = bind.execute(text("SELECT id, permissions FROM roles WHERE code = 'manager'"))
    for role_id, stored_permissions in manager_roles:
        permissions = (
            json.loads(stored_permissions)
            if isinstance(stored_permissions, str)
            else list(stored_permissions)
        )
        if "orders:cancel" in permissions:
            permissions.remove("orders:cancel")
            bind.execute(
                text("UPDATE roles SET permissions = :permissions WHERE id = :role_id"),
                {"permissions": json.dumps(sorted(permissions)), "role_id": role_id},
            )


def downgrade() -> None:
    # O downgrade não devolve a permissão: a política de acesso é intencionalmente restritiva.
    pass
