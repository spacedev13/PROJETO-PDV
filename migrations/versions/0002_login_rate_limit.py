"""add persistent login rate limit

Revision ID: 0002_login_rate_limit
Revises: 0001_initial
Create Date: 2026-11-21
"""

from alembic import op

from pdv.models import Base

revision = "0002_login_rate_limit"
down_revision = "0001_initial"
branch_labels = None
depends_on = None


def upgrade() -> None:
    Base.metadata.tables["login_attempts"].create(bind=op.get_bind(), checkfirst=True)


def downgrade() -> None:
    Base.metadata.tables["login_attempts"].drop(bind=op.get_bind(), checkfirst=True)
