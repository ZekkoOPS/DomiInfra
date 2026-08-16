"""limit role policies to the three Entra application roles"""

from alembic import op
import sqlalchemy as sa

revision = "0009_three_roles"
down_revision = "0008_rbac_policies"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(sa.text("DELETE FROM role_policies WHERE role IN ('auditor', 'viewer')"))


def downgrade() -> None:
    pass
