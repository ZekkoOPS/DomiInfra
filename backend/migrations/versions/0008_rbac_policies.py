"""persistent role permission policies"""

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0008_rbac_policies"
down_revision = "0007_monitoring_alerts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "role_policies",
        sa.Column("role", sa.String(40), primary_key=True),
        sa.Column("permissions", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_by_subject", sa.String(120)),
        sa.Column("updated_by_username", sa.String(120)),
    )


def downgrade() -> None:
    op.drop_table("role_policies")
