"""Add safe connection metadata to inventory."""
from alembic import op
import sqlalchemy as sa

revision = "0002_inventory_connections"
down_revision = "0001_core"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("servers", sa.Column("description", sa.String(300), nullable=False, server_default=""))
    op.add_column("servers", sa.Column("transport", sa.String(20), nullable=False, server_default="ssh"))
    op.add_column("servers", sa.Column("connection_port", sa.Integer(), nullable=False, server_default="22"))
    op.add_column("servers", sa.Column("credential_ref", sa.String(255), nullable=False, server_default=""))


def downgrade() -> None:
    op.drop_column("servers", "credential_ref")
    op.drop_column("servers", "connection_port")
    op.drop_column("servers", "transport")
    op.drop_column("servers", "description")
