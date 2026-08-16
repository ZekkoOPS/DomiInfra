"""allow a safe certificate rotation grace period"""

from alembic import op
import sqlalchemy as sa

revision = "0006_agent_certificate_grace"
down_revision = "0005_agent_enrollment"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("server_agents", sa.Column("previous_certificate_serial", sa.String(160)))
    op.add_column("server_agents", sa.Column("previous_certificate_valid_until", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("server_agents", "previous_certificate_valid_until")
    op.drop_column("server_agents", "previous_certificate_serial")
